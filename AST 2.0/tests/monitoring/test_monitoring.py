"""
test_monitoring.py - watched figures, their rules and alerts (step K1 of docs/design/phase-2.md, section 4).

  * each rule on numbers written down here: outside, inside, and when nothing can be said, with the reason
  * newer data, a cleaned file and a changed rule each lead to a check, done by a worker; no check calls the AI
  * one alert for a rule and a period: two workers at once, a check that is repeated, a crash in between
  * a change during a running check is not missed; an old value that changed is said; what stays outside is not said again
  * viewers look only; an alert goes with its file, its metric and its KPI

Run from the "AST 2.0" folder:   python -m tests.monitoring.test_monitoring
"""
import contextlib
import io
import threading
from datetime import date, timedelta

import pandas as pd

from tests.support import checks, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def the_rules():
    from monitoring import rules, words
    monday = date(2026, 12, 7)
    week = lambda *v: {monday - timedelta(weeks=len(v) - 1 - i): x for i, x in enumerate(v)}
    judge = lambda kind, raw, values, period="week", at=monday: rules.judge(kind, rules.read(kind, raw), period, values, at)

    def refused(kind, raw):
        try:
            rules.read(kind, raw)
            return ""
        except rules.Refused as e:
            return str(e)
    print("== the rules ==")
    got = judge("limit", {"below": 300}, week(400, 290))
    check("below the limit", got.outside and got.facts == {"value": 290, "side": "below", "limit": 300})
    check("exactly on the limit is not outside", not judge("limit", {"below": 290, "above": 400}, week(290)).outside and not judge("limit", {"above": 290}, week(290)).outside)
    check("above the upper one", judge("limit", {"above": 280}, week(290)).facts["side"] == "above")
    got = judge("change", {"percent": 20}, week(400, 290))
    check("a change of -27.5%", got.outside and abs(got.facts["percent"] + 27.5) < 1e-9 and got.facts["before"] == 400 and got.facts["beforeStart"] == "2026-11-30", got)
    check("... only a rise is watched: nothing", not judge("change", {"percent": 20, "direction": "up"}, week(400, 290)).outside and judge("change", {"percent": 20, "direction": "up"}, week(400, 490)).outside)
    check("exactly as much as was said is not more", not judge("change", {"percent": 27.5}, week(400, 290)).outside)
    year = {monday: 50, monday - timedelta(days=364): 100, monday - timedelta(days=7): 50}
    check("against last year: 52 weeks earlier", judge("change", {"percent": 40, "against": "year"}, year).facts["beforeStart"] == "2025-12-08" and not judge("change", {"percent": 40}, year).outside)
    for before, why in ((0, "not above 0"), (-5, "not above 0"), (None, "no value for week of 30 Nov 2026")):
        got = judge("change", {"percent": 1}, week(before, 10))
        check(f"from {before}: no percentage, and it says why", not got.outside and why in got.why_not, got)
    usual = [100, 102, 98, 101, 99, 103, 97, 100, 102, 98, 101, 99]
    got = judge("unusual", {}, week(*usual, 130))
    # the median is 100, half of the distances are 1.5 or less: 4 x 1.4826 x 1.5 = 8.8956
    check("unusual: outside of the band that was worked out by hand", got.outside and abs(got.facts["low"] - 91.1044) < 1e-6 and abs(got.facts["high"] - 108.8956) < 1e-6, got)
    check("... 108 is not", not judge("unusual", {}, week(*usual, 108)).outside and not judge("unusual", {}, week(*usual, 108)).why_not)
    check("... 11 earlier weeks are too few, and equal ones say nothing", "fewer than 12" in judge("unusual", {}, week(*usual[1:], 130)).why_not and "almost all the same" in judge("unusual", {}, week(*[5] * 12, 130)).why_not)
    days = {monday - timedelta(days=n): (1000 if n % 7 else 100 + n % 5) for n in range(0, 100)}
    check("a day is compared with the same weekday, not with the days before", not judge("unusual", {}, days, "day").outside and judge("unusual", {}, {**days, monday: 1000}, "day").outside)
    check("no value: nothing is said", judge("limit", {"below": 5}, week(1, None)).why_not == "There is no value for this period.")
    s = {"above": None, "below": 300.0}
    check("what stays below a limit goes on; a change is new each time", rules.continues("limit", s, "week", week(250, 200), monday) and not rules.continues("limit", s, "week", week(350, 200), monday)
          and not rules.continues("change", {"percent": 1, "direction": "both", "against": "before"}, "week", week(9, 5, 1), monday))
    wrong = [("limit", {}), ("limit", {"above": "5"}), ("limit", {"above": True}), ("limit", {"above": 1, "below": 2}), ("limit", {"above": float("nan")}), ("change", {}), ("change", {"percent": 0}),
             ("change", {"percent": 5, "direction": "left"}), ("change", {"percent": 5, "sql": "x"}), ("unusual", {"factor": 1}), ("late", {}), ("limit", "x")]
    check("settings that make no sense are refused, each with a sentence", all(refused(k, r) for k, r in wrong), [w for w in wrong if not refused(*w)])
    said = lambda kind, facts, period="week": words.sentence(kind, monday, {"metric": "Net revenue", "unit": "₹", "period": period, **facts})
    check("the sentences", [said("limit", {"value": 290, "side": "below", "limit": 300}), said("change", {"value": 290, "before": 400, "beforeStart": "2026-11-30", "percent": -27.5}),
                            said("unusual", {"value": -1234.5, "low": 91.104, "high": 0.0123, "revised": {"to": 7}}, "day")] ==
          ["Net revenue was ₹290 in the week of 7 Dec 2026. That is below the limit of ₹300.", "Net revenue fell by 27.5% in the week of 7 Dec 2026: from ₹400 in the week of 30 Nov 2026 to ₹290.",
           "Net revenue was −₹1,234.50 on 7 Dec 2026. Usually it is between ₹91.10 and ₹0.0123. This value was revised from −₹1,234.50 to ₹7."],
          [said("limit", {"value": 290, "side": "below", "limit": 300}), said("unusual", {"value": -1234.5, "low": 91.104, "high": 0.0123, "revised": {"to": 7}}, "day")])


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from jobs import worker as app_worker
    from llm import llm_provider
    from monitoring import watch
    from storage import job_queue, kpi_rows
    the_rules()
    asked = []
    llm_provider._call_groq = llm_provider._call_fallback = lambda *a, **k: asked.append(1) or "[]"
    asha = signed.client(api)
    root = signed.database().connect("ast_owner", autocommit=True)
    count = lambda t: root.execute(f"SELECT count(*) FROM {t}").fetchone()[0]

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def table(*weeks, start="2026-10-05"):
        """One row for each week."""
        return pd.DataFrame({"day": [(pd.Timestamp(start) + pd.Timedelta(weeks=i)).strftime("%Y-%m-%d") for i in range(len(weeks))], "amount": [float(w) for w in weeks], "note": "x"})

    def upload(name, df, who=asha):
        url = send(who, "POST", "/upload", data=df.to_csv(index=False).encode(), headers={"x-filename": name})["url"]
        send(who, "POST", "/profile", {"fileUrl": url, "filename": name})
        return next(d["id"] for d in send(who, "GET", "/datasets")["datasets"] if d["name"] == name)

    def newer(feed, name, df, upto, who=asha, **more):
        return send(who, "POST", f"/feeds/{feed}/files", {"datasetId": upload(name, df, who), "completeTo": upto, **more})
    do = lambda: checks.do()

    def quiet(fn):
        with contextlib.redirect_stdout(io.StringIO()):
            return fn()
    alerts = lambda state="open", who=asha: send(who, "GET", f"/alerts?state={state}")["alerts"]
    said = lambda state="open": [a["sentence"] for a in alerts(state)]

    print("\n== newer data ==")
    file = upload("1.csv", table(400, 410))                                  # weeks of 5 and 12 October
    feed = send(asha, "POST", "/feeds", {"name": "Sales", "datasetId": file, "dateColumn": "day", "completeTo": "2026-10-18"})["feed"]["id"]
    check("without a metric there is nothing to check", quiet(do) == 0 and count("jobs") == 0)
    metric = send(asha, "POST", "/metrics", {"feedId": feed, "name": "Revenue", "definition": {"calculation": {"agg": "sum", "column": "amount"}, "unit": "₹"}})["metric"]["id"]
    rules = [{"kind": "limit", "settings": {"below": 300}}, {"kind": "change", "settings": {"percent": 20}}, {"kind": "unusual"}]
    kpi = send(asha, "POST", "/kpis", {"metricId": metric, "target": 450, "rules": rules})["kpi"]
    check("a watched figure has its value, target and rules; the one that cannot say anything yet says why", kpi["target"] == 450 and [v["value"] for v in kpi["last"]["values"]] == [400, 410]
          and {r["kind"]: bool(r["why"]) for r in kpi["rules"]} == {"limit": False, "change": False, "unusual": True}, kpi)
    check("twice for the same period is refused", "watched already" in send(asha, "POST", "/kpis", {"metricId": metric, "rules": []})["error"])
    check("a wrong rule is refused, and nothing is saved", "below the upper" in send(asha, "POST", "/kpis", {"metricId": metric, "period": "month", "rules": [{"kind": "limit", "settings": {"above": 1, "below": 2}}]})["error"] and count("kpis") == 1)
    check("a check was asked for, and it finds nothing", send(asha, "GET", "/kpis")["checking"] is True and quiet(do) == 1 and alerts() == [] and send(asha, "GET", "/kpis")["checking"] is False)
    got = newer(feed, "2.csv", table(400, 410, 290), "2026-10-25")
    check("newer data is used at once and checked by the worker", got["state"] == "current" and count("alerts") == 0 and quiet(do) == 1, got)
    check("two rules, two alerts, with the figures", sorted(said()) == ["Revenue fell by 29.27% in the week of 19 Oct 2026: from ₹410 in the week of 12 Oct 2026 to ₹290.", "Revenue was ₹290 in the week of 19 Oct 2026. That is below the limit of ₹300."], said())
    check("the header gets the number", send(asha, "GET", "/alerts?state=count") == {"success": True, "open": 2})

    print("\n== once only ==")
    space = asha.user_id
    for _ in range(3):
        watch.run(space, feed)
    check("a check that is repeated adds nothing", count("alerts") == 2)
    root.execute("DELETE FROM alerts")
    meet, real, new = threading.Barrier(2), kpi_rows.alerts, []

    def together(*a, **k):
        out = real(*a, **k)
        with contextlib.suppress(threading.BrokenBarrierError):
            meet.wait(5)
        return out
    kpi_rows.alerts = together
    threads = [threading.Thread(target=lambda: new.append(watch.run(space, feed))) for _ in range(2)]
    [t.start() for t in threads], [t.join() for t in threads]
    kpi_rows.alerts = real
    check("two workers at the same moment: one alert for each rule", sum(new) == 2 and count("alerts") == 2, new)
    root.execute("DELETE FROM alerts")
    real_note, noted = kpi_rows.note_alert, []

    def dies(*a):
        if noted:
            raise SystemExit("killed")
        noted.append(1)
        return real_note(*a)
    kpi_rows.note_alert = dies
    with contextlib.suppress(SystemExit):
        watch.run(space, feed)
    kpi_rows.note_alert = real_note
    half = count("alerts")
    watch.run(space, feed)
    check("stopped after the first alert, then done again: both are there once", half == 1 and count("alerts") == 2, half)
    send(asha, "PATCH", f"/kpis/{kpi['id']}", {"target": 450, "rules": rules})
    root.execute("UPDATE jobs SET status = 'running', attempt = 1, started_at = clock_timestamp(), lease_until = clock_timestamp() - interval '1 minute' WHERE kind = 'check_feed' AND status = 'waiting'")
    check("the worker was killed: the check is taken again by itself", quiet(do) == 1 and root.execute("SELECT count(*) FROM jobs WHERE kind = 'check_feed' AND status = 'done' AND crashes = 1").fetchone()[0] == 1)

    print("\n== what stays outside, and what is revised ==")
    newer(feed, "3.csv", table(400, 410, 290, 280), "2026-11-01"), quiet(do)
    check("still below the limit, and hardly changed: nothing new", count("alerts") == 2, said())
    newer(feed, "4.csv", table(400, 410, 290, 280, 310), "2026-11-08"), quiet(do)
    newer(feed, "5.csv", table(400, 410, 290, 280, 310, 299), "2026-11-15"), quiet(do)
    check("it recovered and fell again: that is new", len([s for s in said() if "limit" in s]) == 2, said())
    newer(feed, "6.csv", table(400, 432, 305, 280, 310, 299), "2026-11-15"), quiet(do)
    revised = [a["sentence"] for a in alerts() if a["start"] == "2026-10-19"]
    check("newer data changed an old week: its alerts say so, and no new one is made", len(revised) == 2 and all("This value was revised from ₹290 to ₹305." in s for s in revised) and count("alerts") == 3, said())
    newer(feed, "7.csv", table(400, 410, 290, 280, 310, 299), "2026-11-15"), quiet(do)
    check("... and not any more when it is as it was", not any("revised" in s for s in said()), said())

    print("\n== other changes ==")
    before = count("alerts")
    file = next(d for d in send(asha, "GET", "/datasets")["datasets"] if d["name"] == "7.csv")
    opened = send(asha, "POST", f"/datasets/{file['id']}/open")
    url = opened.get("fileUrl") or opened.get("url") or (opened.get("dataset") or {}).get("fileUrl")
    root.execute("DELETE FROM jobs WHERE kind = 'check_feed'")
    done = send(asha, "POST", "/clean/scale", {"fileUrl": url, "filename": "7.csv", "columns": ["amount"]})
    waiting = root.execute("SELECT count(*) FROM jobs WHERE kind = 'check_feed' AND status = 'waiting'").fetchone()[0]
    quiet(do)
    if waiting:
        check("the current file was cleaned: it is computed again", 0 < send(asha, "GET", f"/kpis/{kpi['id']}")["kpi"]["last"]["values"][-1]["value"] < 1, done)
    else:
        from storage import versions
        versions.add(space, file["id"], table(400, 410, 290, 280, 310, 299).assign(day=lambda d: pd.to_datetime(d["day"]), amount=lambda d: d["amount"] / 1000), "scale")
        check("the current file was changed: a check is recorded with the change", root.execute("SELECT count(*) FROM jobs WHERE kind = 'check_feed' AND status = 'waiting'").fetchone()[0] == 1, done)
        quiet(do)
        check("... and it is computed again", send(asha, "GET", f"/kpis/{kpi['id']}")["kpi"]["last"]["values"][-1]["value"] == 0.299)
    check("the alert of the last week is not repeated, only revised", count("alerts") == before and any("revised" in s for s in said()), (before, said()))
    from storage import versions
    root.execute("DELETE FROM jobs WHERE kind = 'check_feed'")

    def fails(_conn):
        raise versions.Refused("stopped")
    with contextlib.suppress(versions.Refused):
        versions.add(space, file["id"], table(1, 2), "fill", also=fails)
    check("a change that is not recorded leads to no check", root.execute("SELECT count(*) FROM jobs WHERE kind = 'check_feed'").fetchone()[0] == 0)

    real_run, inside = watch.run, []

    def changed_meanwhile(*a, **k):
        out = real_run(*a, **k)
        if not inside:
            inside.append(1)
            root.execute("DELETE FROM alerts")
            send(asha, "PATCH", f"/kpis/{kpi['id']}", {"target": None, "rules": [{"kind": "limit", "settings": {"above": 0.1}}]})
        return out
    send(asha, "PATCH", f"/kpis/{kpi['id']}", {"target": 1, "rules": rules})
    watch.run = changed_meanwhile
    n = quiet(do)
    watch.run = real_run
    check("a rule changed while its check was running: the same check looks once more", n == 1 and any("above the limit of ₹0.1" in s for s in said("all")), (n, said("all")))
    off = [{"kind": k["kind"], "settings": k["settings"], "enabled": False} for k in [{"kind": "limit", "settings": {"above": 0.1}}, {"kind": "change", "settings": {"percent": 1}}, {"kind": "unusual", "settings": {}}]]
    root.execute("DELETE FROM alerts")
    send(asha, "PATCH", f"/kpis/{kpi['id']}", {"target": None, "rules": off}), quiet(do)
    check("rules that are switched off say nothing", count("alerts") == 0)
    check("no check has asked the AI", not asked)

    print("\n== broken ==")
    from metrics import values
    real_verify = values.plan_verify.verify
    values.plan_verify.verify = lambda *a: type("V", (), {"status": "mismatch"})()
    newer(feed, "8.csv", table(400, 410, 290, 280, 310, 299, 300), "2026-11-22", accept=["cleaned"]), quiet(do)
    values.plan_verify.verify = real_verify
    check("two computations differ: one alert in words, and no figure", len(said()) == 1 and said()[0] == f"Revenue: {__import__('metrics.catalogue', fromlist=['x']).NOT_VERIFIED}" and send(asha, "GET", "/kpis")["kpis"][0]["last"]["values"] == [], said())

    print("\n== in a team ==")
    sales = signed.team("Sales", asha="owner", ben="editor", cleo="viewer", dan="editor")
    ben, cleo, dan, boss = (asha.another(n).within(sales) for n in ("ben", "cleo", "dan", "asha"))
    theirs = upload("t.csv", table(400, 100), ben)
    shared = send(ben, "POST", "/feeds", {"name": "Sales", "datasetId": theirs, "dateColumn": "day", "completeTo": "2026-10-18"})["feed"]["id"]
    metric = send(ben, "POST", "/metrics", {"feedId": shared, "name": "Revenue", "definition": {"calculation": {"agg": "sum", "column": "amount"}}})["metric"]["id"]
    watched = send(dan, "POST", "/kpis", {"metricId": metric, "rules": [{"kind": "limit", "settings": {"below": 300}}]})["kpi"]["id"]
    quiet(do)
    alert = alerts(who=cleo)[0]
    check("a viewer sees the figure and the alert", send(cleo, "GET", "/kpis")["kpis"][0]["id"] == watched and "below the limit" in alert["sentence"])
    tries = [send(cleo, "PATCH", f"/alerts/{alert['id']}", {"state": "closed"}), send(cleo, "PATCH", f"/kpis/{watched}", {"rules": []}), send(cleo, "POST", "/kpis", {"metricId": metric}), send(cleo, "DELETE", f"/kpis/{watched}")]
    check("... and changes neither", not any(t.get("success") for t in tries) and alerts(who=cleo)[0]["state"] == "open", tries)
    after = send(ben, "PATCH", f"/alerts/{alert['id']}", {"state": "seen", "note": "Holiday week"})["alert"]
    check("an editor marks it as seen, with a note and their name", after["state"] == "seen" and after["note"] == "Holiday week" and after["handledBy"] == "ben@example.com" and send(cleo, "GET", "/alerts?state=count")["open"] == 0, after)
    check("somebody of another workspace gets none of it", send(asha, "GET", f"/alerts/{alert['id']}")["success"] is False and send(asha, "PATCH", f"/alerts/{alert['id']}", {"state": "open"})["success"] is False and send(asha, "GET", f"/kpis/{watched}")["success"] is False)
    check("an editor does not delete what a colleague watches, nor the metric behind it", not send(ben, "DELETE", f"/kpis/{watched}")["success"] and not send(ben, "DELETE", f"/metrics/{metric}")["success"])
    signed.put_in(sales, "dan", None)
    root.execute("DELETE FROM jobs WHERE kind = 'check_feed'")
    newer(shared, "t2.csv", table(400, 100, 90), "2026-10-25", ben)
    check("the person who chose the figure left the team: it is still checked for the others", quiet(do) == 1 and send(ben, "GET", f"/kpis/{watched}")["kpi"]["last"]["values"][-1]["value"] == 90)

    print("\n== deleted ==")
    goes = send(boss, "GET", f"/datasets/{theirs}/deletion")
    check("the confirmation of the file counts its alerts", any("1 alert that came from it" in g for g in goes["goes"]), goes)
    check("... and they go with it", send(boss, "DELETE", f"/datasets/{theirs}")["success"] and alerts("all", boss) == [])
    goes = send(boss, "GET", f"/metrics/{metric}/deletion")
    check("the metric names its place on the Monitor page", any("Monitor page" in g for g in goes["goes"]), goes)
    check("... which goes with it", send(boss, "DELETE", f"/metrics/{metric}")["success"] and send(boss, "GET", "/kpis")["kpis"] == [])
    check("a figure that is not watched any more leaves the metric", send(asha, "DELETE", f"/kpis/{kpi['id']}")["success"] and count("kpis") == 0 and len(send(asha, "GET", "/metrics")["metrics"]) == 1)
    log = signed.audit_text()
    check("the log says what was done, without names, notes or figures", all(f'"{e}"' in log for e in ("kpi_made", "kpi_changed", "kpi_deleted", "alert_handled")) and not any(x in log for x in ("Holiday", "Revenue")))
    check("a check is about 3 tries after a crash and never in the way of other jobs", job_queue.KINDS["check_feed"].retries == 3 and app_worker.AT_ONCE["checks"] == 1)
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
