"""
test_dashboards.py - dashboards with figures and pinned answers (step D1 of docs/design/phase-2.md, section 6.2).

  * a figure follows newer data without an AI call; a pinned answer stays the picture of its day and says which version it was
  * what cannot be computed says why, and never shows an older figure
  * a tile goes with its metric, its answer or their file; the confirmation counts it
  * viewers look only; five pages and twelve tiles, also when several people add at the same moment
  * an answer keeps its plan, and only a plan that a metric can say exactly becomes one

Run from the "AST 2.0" folder:   python -m tests.api.test_dashboards
"""
import contextlib
import io
import json
import threading
import uuid

import pandas as pd

from tests.support import checks, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from analysis import query_engine
    from llm import llm_provider
    from storage import saved
    asked = []
    plan = {"select": [{"column": "region"}, {"agg": "sum", "column": "amount", "as": "total"}], "filters": [{"column": "status", "op": "=", "value": "paid"}], "group_by": ["region"]}
    says = [plan]

    def ai(prompt, *a, **k):
        asked.append(prompt)
        return json.dumps(says[0])
    query_engine.llm_with_fallback = ai
    llm_provider._call_groq = lambda *a, **k: ai("")
    asha = signed.client(api)
    root = signed.database().connect("ast_owner", autocommit=True)
    count = lambda t: root.execute(f"SELECT count(*) FROM {t}").fetchone()[0]

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def table(*weeks):
        rows = [((pd.Timestamp("2026-10-05") + pd.Timedelta(weeks=i)).strftime("%Y-%m-%d"), r, w / 2, "paid") for i, w in enumerate(weeks) for r in ("North", "South")]
        return pd.DataFrame(rows, columns=["day", "region", "amount", "status"])

    def upload(who, name, df):
        url = send(who, "POST", "/upload", data=df.to_csv(index=False).encode(), headers={"x-filename": name})["url"]
        send(who, "POST", "/profile", {"fileUrl": url, "filename": name})
        return url, next(d["id"] for d in send(who, "GET", "/datasets")["datasets"] if d["name"] == name)

    def quiet(fn):
        with contextlib.redirect_stdout(io.StringIO()):
            return fn()
    team = signed.team("Sales", asha="owner", ben="editor", cleo="viewer", dan="editor")
    boss, ben, cleo, dan = (asha.another(n).within(team) for n in ("asha", "ben", "cleo", "dan"))

    print("== a figure ==")
    url, first = upload(ben, "one.csv", table(400, 410))
    feed = send(ben, "POST", "/feeds", {"name": "Sales", "datasetId": first, "dateColumn": "day", "completeTo": "2026-10-18"})["feed"]["id"]
    metric = send(ben, "POST", "/metrics", {"feedId": feed, "name": "Revenue", "definition": {"calculation": {"agg": "sum", "column": "amount"}, "unit": "₹"}})["metric"]["id"]
    made = send(ben, "POST", "/dashboards", {"name": "  Monday  "})
    page = made["dashboard"]["id"]
    pin = lambda who, what, item, at=None, **more: send(who, "POST", f"/dashboards/{at or page}/pin", {"what": what, "id": item, **more})
    look = lambda who=cleo, at=None: send(who, "GET", f"/dashboards/{at or page}")["dashboard"]
    got = pin(ben, "metric", metric, forecast=True)
    tile = look()["tiles"][0]
    check("a dashboard with a figure, its values and why there is no forecast yet", made["dashboard"]["name"] == "Monday" and got["success"] and [v["value"] for v in tile["series"]["values"]] == [400, 410] and "at least 23" in tile["forecast"]["why"], tile)
    check("the same figure twice is refused, for months it is another tile", "already" in pin(ben, "metric", metric)["error"] and pin(ben, "metric", metric, period="month")["success"])
    before = len(asked)
    _, second = upload(ben, "two.csv", table(400, 410, 290))
    send(ben, "POST", f"/feeds/{feed}/files", {"datasetId": second, "completeTo": "2026-10-25"})
    waiting = look()
    check("newer data: until it is computed the tile says so, and shows no older figure", waiting["checking"] is True and waiting["tiles"][0]["why"] == "It is not computed yet for the current data." and waiting["tiles"][0]["series"] is None, waiting["tiles"][0])
    quiet(checks.do)
    tile = look()["tiles"][0]
    check("... then it shows the new week, without an AI call", tile["series"]["values"][-1]["value"] == 290 and tile["series"]["completeTo"] == "2026-10-25" and tile["why"] == "" and len(asked) == before, tile)
    from metrics import values
    real, values.plan_verify.verify = values.plan_verify.verify, lambda *a: type("V", (), {"status": "mismatch"})()
    _, third = upload(ben, "three.csv", table(400, 410, 290, 300))
    send(ben, "POST", f"/feeds/{feed}/files", {"datasetId": third, "completeTo": "2026-11-01"}), quiet(checks.do)
    values.plan_verify.verify = real
    tile = look()["tiles"][0]
    check("two computations differ: the reason, and no figure", "did not agree" in tile["why"] and tile["series"] is None and tile["forecast"] is None, tile)

    print("\n== a pinned answer ==")
    answer = send(ben, "POST", "/analyze", {"fileUrl": url, "filename": "one.csv", "query": "total amount for each region"})
    item = answer["saved"]["id"]
    body = send(ben, "GET", f"/history/{item}")
    check("an answer keeps its plan", body["response"].get("plan", {}).get("group_by") == ["region"], body)
    check("it is pinned", pin(ben, "answer", item)["success"])
    tile = look()["tiles"][-1]
    check("the tile names it with its day; the page opens the answer as it was saved", tile["what"] == "answer" and tile["itemId"] == item and tile["title"] == "total amount for each region" and tile["savedAt"] and "series" not in tile, tile)
    from storage import versions
    versions.add(signed.space(team, "ben", "editor"), first, table(1, 1).assign(day=lambda d: pd.to_datetime(d["day"])), "scale")
    again = send(cleo, "GET", f"/history/{item}")
    check("... when the file changes, the picture does not, and it is known that it changed", again["response"]["resultData"] == body["response"]["resultData"] and again["sources"][0]["changed"] is True, again.get("sources"))
    report = uuid.uuid4()
    quiet(lambda: saved.save_result(signed.space(team, "ben", "editor"), report, saved.REPORT, "Report", "{}", [saved.Source(uuid.UUID(first), None)]))
    check("a whole report is refused, in words", "does not fit" in pin(ben, "result", str(report))["error"])

    print("\n== turn into a metric ==")
    turned = send(ben, "POST", "/metrics/from-answer", {"answerId": item})
    want = {"calculation": {"agg": "sum", "column": "amount"}, "filters": [{"column": "status", "op": "=", "value": "paid"}], "splits": ["region"]}
    check("the same calculation, its filter and its groups, and nothing is saved", turned["feedId"] == feed and all(turned["written"]["definition"][k] == v for k, v in want.items()) and count("metrics") == 1, turned)
    from metrics.definition import Unusable, from_plan

    def no(p):
        try:
            return str(from_plan(p)) if False else (from_plan(p), "")[1]
        except Unusable as e:
            return str(e)
    refused = [no(None), no({}), no({"select": [{"column": "amount"}]}), no({"select": [{"agg": "sum", "column": "a"}, {"agg": "avg", "column": "a"}]}), no({"select": [{"agg": "std", "column": "a"}]})]
    check("no plan, no figure, two figures, a calculation that metrics do not have: each is refused in words", all(refused), refused)
    check("a count of a column counts the rows where it is filled in", from_plan({"select": [{"agg": "count", "column": "a"}], "filters": []}) == {"calculation": {"agg": "count", "column": None}, "filters": [{"column": "a", "op": "not_null"}], "splits": []})
    limited = from_plan({**plan, "limit": 3, "order_by": [{"by": "total", "dir": "desc"}]})
    check("the order and the number of rows are no part of a metric", set(limited) == {"calculation", "filters", "splits"})
    check("somebody else's answer: not available", send(asha, "POST", "/metrics/from-answer", {"answerId": item})["success"] is False)

    print("\n== order, limits, roles ==")
    ids = [t["id"] for t in look()["tiles"]]
    after = send(ben, "PATCH", f"/dashboards/{page}", {"name": "Week", "order": [ids[2], str(uuid.uuid4()), ids[2]]})["dashboard"]
    check("the order is changed; what was not named stays behind it, and nothing is lost", after["name"] == "Week" and [t["id"] for t in after["tiles"]] == [ids[2], ids[0], ids[1]], after)
    tries = [send(cleo, "POST", "/dashboards", {"name": "Mine"}), pin(cleo, "metric", metric, period="day"), send(cleo, "PATCH", f"/dashboards/{page}", {"name": "x"}), send(cleo, "POST", f"/dashboards/{page}/unpin", {"tileId": ids[0]}), send(cleo, "DELETE", f"/dashboards/{page}")]
    check("a viewer changes nothing", not any(t.get("success") for t in tries) and look() == after | {"checking": look()["checking"]}, tries)
    own = send(asha, "POST", "/dashboards", {"name": "Own"})["dashboard"]["id"]
    check("nothing of another workspace is pinned, and no tile of it is taken off", pin(asha, "metric", metric, own)["success"] is False and pin(asha, "answer", item, own)["success"] is False and send(asha, "POST", f"/dashboards/{own}/unpin", {"tileId": ids[0]})["success"] is False
          and send(asha, "GET", f"/dashboards/{page}")["success"] is False and send(asha, "GET", f"/dashboards/{own}")["dashboard"]["tiles"] == [])
    from storage import dashboards
    results, space = [], signed.space(team, "ben", "editor")
    meet = threading.Barrier(6)

    def many(fn):
        def go():
            meet.wait()
            try:
                results.append(fn())
            except dashboards.Refused:
                results.append(None)
        results.clear()
        threads = [threading.Thread(target=go) for _ in range(6)]
        [t.start() for t in threads], [t.join() for t in threads]
        return sum(r is not None for r in results)
    check("six new pages at the same moment: five pages in all", many(lambda: dashboards.make(space, uuid.uuid4().hex)) == 4 and len(dashboards.list_all(space)) == 5)
    other = next(d.id for d in dashboards.list_all(space) if str(d.id) != page)
    items = [str(saved.save_answer(space, "question", saved.Source(uuid.UUID(second), None), f"q{i}", "{}")) for i in range(16)]
    for i in items[:10]:
        dashboards.pin(space, other, "answer", uuid.UUID(i))
    rest = iter(items[10:])
    check("six tiles at the same moment on a page with ten: twelve", many(lambda: dashboards.pin(space, other, "answer", uuid.UUID(next(rest)))) == 2 and len(dashboards.get(space, other).tiles) == 12)
    positions = [r[0] for r in root.execute("SELECT position FROM dashboard_tiles WHERE dashboard_id = %s ORDER BY 1", (other,)).fetchall()]
    check("... each with a place of its own", len(set(positions)) == 12, positions)
    pin(dan, "metric", metric, period="day")
    said = send(ben, "GET", f"/dashboards/{page}/deletion")
    check("an editor does not delete a page that a colleague has pinned to", said["success"] is False and send(ben, "DELETE", f"/dashboards/{page}")["success"] is False and look()["name"] == "Week", said)
    check("any editor takes a tile off; the metric stays", send(ben, "POST", f"/dashboards/{page}/unpin", {"tileId": look()["tiles"][-1]["id"]})["success"] and count("metrics") == 1 and len(look()["tiles"]) == 3)

    print("\n== deleted ==")
    goes = lambda path: " ".join(send(boss, "GET", path + "/deletion")["goes"])
    check("the confirmation of an answer counts its tile", "1 tile on a dashboard" in goes(f"/history/{item}"), goes(f"/history/{item}"))
    check("... which goes with it", send(boss, "DELETE", f"/history/{item}")["success"] and [t["what"] for t in look()["tiles"]] == ["metric", "metric"])
    check("a file: the tiles of its answers", "12 tiles on a dashboard" in goes(f"/datasets/{second}") and send(boss, "DELETE", f"/datasets/{second}")["success"] and dashboards.get(space, other).tiles == [])
    check("the regular table and the metric count theirs", "2 tiles on a dashboard" in goes(f"/feeds/{feed}") and "2 tiles on a dashboard" in goes(f"/metrics/{metric}"))
    send(boss, "DELETE", f"/datasets/{third}")
    check("without a current file the tile says what it waits for", "waiting for a file" in look()["tiles"][0]["why"], look()["tiles"][0])
    check("a metric takes its tiles with it, the page stays", send(boss, "DELETE", f"/metrics/{metric}")["success"] and look()["tiles"] == [])
    check("an owner deletes a page", send(boss, "DELETE", f"/dashboards/{page}")["success"] and len(send(boss, "GET", "/dashboards")["dashboards"]) == 4)
    log = signed.audit_text()
    check("the log says what was done, without a name", all(f'"{e}"' in log for e in ("dashboard_made", "dashboard_changed", "dashboard_deleted")) and "Monday" not in log)
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
