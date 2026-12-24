"""
test_bi_isolation.py - the ids of regular tables, metrics and everything on them mean nothing in another workspace.

The places for an id are found in the routes themselves: in the address ({feed_id}) and in the request (feedId). In each of them stands
in turn Ben's id, one that never existed, and none at all, with ids of Asha's own things in all other places. The three answers must be
the same, and afterwards nothing of Ben's has changed. A route with a place that this test cannot fill makes it fail.

Run from the "AST 2.0" folder:   python -m tests.api.test_bi_isolation
"""
import contextlib
import io
import os
import re
import uuid
from datetime import date, time

from tests.support import signed, signing

os.environ["AST_QUERY_PLAN"] = "0"
FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
NEVER = "00000000-0000-4000-8000-000000000000"
MARK = "Quillon"                    # is in every name and cell of Ben's, and nowhere else
TABLES = ["datasets", "history", "results", "feeds", "feed_files", "metrics", "metric_versions", "metric_runs", "metric_values", "kpis", "alert_rules", "alerts", "schedules", "dashboards", "dashboard_tiles",
          "briefs", "brief_sources", "brief_writers", "memory_entries", "cleaning_states", "cleaning_lists", "cleaning_proposals", "cleaning_decisions", "feed_recipes", "cleaning_work", "cleaning_help"]


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from llm import llm_provider
    llm_provider._call_groq, llm_provider.fallback_configured = (lambda *a, **k: ""), lambda: False
    asha = signed.client(api)
    ben = asha.another("ben")
    root = signed.database().connect("ast_owner", autocommit=True)
    routes = [r for r in api.app.routes if getattr(getattr(r, "endpoint", None), "__module__", "") == "bi_routes"]
    there = {(m, r.path) for r in routes for m in r.methods}

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {}))

    def things(who, mark):
        """One of everything that this version of the app has."""
        ok = lambda method, path, body=None: (lambda r: r if r.get("success") else check(f"{method} {path} for {mark}", False, r) or r)(send(who, method, path, body).json())
        rows = b"day,region,amount\n" + b"".join(b"2026-11-%02d,%s,%d\n" % (d, r, d * 10) for d in range(1, 22) for r in (mark.encode() + b"town", b"South"))
        url = send(who, "POST", "/upload", data=rows, headers={"x-filename": f"{mark}.csv"}).json()["url"]
        file = {"fileUrl": url, "filename": f"{mark}.csv"}
        ok("POST", "/profile", file)
        out = {"url": url, "dataset": next(d["id"] for d in ok("GET", "/datasets")["datasets"] if d["name"] == f"{mark}.csv")}
        out["answer"] = ok("POST", "/analyze", {**file, "query": "what is the sum of amount?"})["saved"]["id"]
        out["feed"] = ok("POST", "/feeds", {"name": f"{mark} orders", "datasetId": out["dataset"], "dateColumn": "day", "completeTo": "2026-11-21"})["feed"]["id"]
        if ("POST", "/metrics") in there:
            out["metric"] = ok("POST", "/metrics", {"feedId": out["feed"], "name": f"{mark} total", "definition": DEFINED})["metric"]["id"]
        if ("POST", "/kpis") in there:
            from tests.support import checks
            out["kpi"] = ok("POST", "/kpis", {"metricId": out["metric"], "target": 5, "rules": [{"kind": "limit", "settings": {"above": 1}}]})["kpi"]["id"]
            with contextlib.redirect_stdout(io.StringIO()):
                checks.do()
            out["alert"] = ok("GET", "/alerts")["alerts"][0]["id"]
        if ("GET", "/schedules") in there:
            from storage import schedules
            out["schedule"] = str(schedules.put(who.user_id, "brief", None, 1, time(8), "UTC", True).id)
        if ("POST", "/dashboards") in there:
            out["board"] = ok("POST", "/dashboards", {"name": f"{mark} page"})["dashboard"]["id"]
            out["tile"] = ok("POST", f"/dashboards/{out['board']}/pin", {"what": "metric", "id": out["metric"]})["dashboard"]["tiles"][0]["id"]
        if ("GET", "/briefs") in there:
            from storage import brief_rows, feeds
            now = feeds.get(who.user_id, out["feed"]).current
            out["brief"] = str(brief_rows.add(who.user_id, date(2026, 11, 9), {"name": "week of 9 Nov 2026", "figures": [{"name": f"{mark} total"}]}, [{"text": f"{mark} text"}], [],
                                              [brief_rows.Source(uuid.UUID(out["feed"]), now.dataset_id, now.version_id, now.complete_to)], True))
        if ("POST", "/memory") in there:
            out["entry"] = ok("POST", "/memory", {"kind": "word", "text": f"{mark}word", "metricId": out["metric"]})["entry"]["id"]
        return out

    DEFINED = {"calculation": {"agg": "sum", "column": "amount"}}
    his, hers = things(ben, MARK), things(asha, "Tamsin")
    check("each of them has the same kinds of things", set(his) == set(hers) and all(his.values()) and all(hers.values()), (his, hers))

    in_path = {"feed_id": "feed", "metric_id": "metric", "kpi_id": "kpi", "alert_id": "alert", "schedule_id": "schedule", "dashboard_id": "board", "brief_id": "brief", "entry_id": "entry"}
    in_body = {"fileUrl": "url", "datasetId": "dataset", "feedId": "feed", "metricId": "metric", "answerId": "answer", "tileId": "tile", "order": "tile"}
    seen = {"seen": "0" * 64}
    bodies = {      # what else a request needs; with a list, each is asked. "id" says what the field `id` holds
        ("POST", "/feeds"): {"name": "new", "dateColumn": "day", "completeTo": "2026-11-21"}, ("POST", "/feeds/offer"): {"filename": "x.csv"}, ("POST", "/feeds/{feed_id}/files"): {"completeTo": "2026-11-21"},
        ("POST", "/feeds/{feed_id}/daily"): {"link": "x", "enabled": False}, ("PATCH", "/feeds/{feed_id}"): {"name": "other"},
        ("POST", "/metrics"): {"name": "new", "definition": DEFINED}, ("POST", "/metrics/preview"): {"definition": DEFINED}, ("POST", "/metrics/from-words"): {"text": "number of orders"},
        ("PATCH", "/metrics/{metric_id}"): {"version": 1, "name": "other"}, ("PATCH", "/alerts/{alert_id}"): {"state": "seen", "note": "n"},
        ("POST", "/dashboards/{dashboard_id}/pin"): [{"what": "metric", "id": "metric", "period": "day"}, {"what": "answer", "id": "answer"}, {"what": "result", "id": "answer"}],
        ("PATCH", "/dashboards/{dashboard_id}"): {"name": "other"},
        ("PATCH", "/briefs/{brief_id}"): {**seen, "lines": ["x"]}, ("POST", "/briefs/{brief_id}/decide"): {**seen, "approve": True}, ("PATCH", "/memory/{entry_id}"): {"enabled": False},
        ("POST", "/memory"): [{"kind": "word", "text": "sales", "leave": "feedId"}, {"kind": "rule", "rule": {"column": "region", "op": "=", "value": "South"}, "leave": "metricId"}, {"kind": "note", "text": "a note", "leave": "metricId"}],
    }
    bodies[("POST", "/memory/preview")] = bodies["POST", "/memory"]

    def state() -> dict:
        have = {r[0] for r in root.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()}
        return {t: sorted(map(repr, root.execute(f"SELECT * FROM {t} WHERE workspace_id = %s", (ben.user_id,)).fetchall())) for t in TABLES if t in have}

    before, asked = state(), 0
    order = lambda r: (sorted(r.methods)[0] == "DELETE", r.path)            # deleting comes last, so that Asha's own things are there until then
    for r in sorted(routes, key=order):
        method = sorted(r.methods - {"HEAD"})[0]
        places = re.findall(r"\{(\w+)\}", r.path)
        fields = set(getattr(r.body_field.field_info.annotation, "model_fields", {})) if getattr(r, "body_field", None) is not None else set()
        unknown = [p for p in places if p not in in_path] + [f for f in fields if (f.lower().endswith("id") or f.lower().endswith("url")) and f not in in_body and f != "id"]
        check(f"{method} {r.path}: every place for an id is known here", not unknown, unknown)
        extra = bodies.get((method, r.path), {})
        for more in extra if isinstance(extra, list) else [extra]:
            more = dict(more)
            left = more.pop("leave", None)
            holds = {**{p: in_path[p] for p in places}, **{f: in_body[f] for f in fields if f in in_body and f != left}, **({"id": more.pop("id")} if "id" in fields else {})}
            for place, kind in holds.items():
                answers = []
                for wanted in (his[kind], "local://" + "0" * 32 if kind == "url" else NEVER, "not-an-id"):
                    ids = {**{p: hers[k] for p, k in holds.items()}, place: wanted}
                    body = None if not fields and method in ("GET", "DELETE") else {**more, **{f: [i] if f == "order" else i for f, i in ids.items() if f not in places}}
                    got = send(asha, method, r.path.format(**{p: ids[p] for p in places}), body)
                    answers.append((got.status_code, got.text))
                asked += 1
                check(f"{method} {r.path}, {place}{' of a ' + str(more.get('what') or more.get('kind')) if isinstance(extra, list) else ''}: Ben's id, one that never existed and none at all get the same answer",
                      answers[0] == answers[1] == answers[2] and answers[0][0] == 200 and (place == "order" or '"success":false' in answers[0][1]) and MARK not in answers[0][1], answers)
    check("this asked about every kind of thing", asked >= len(his), asked)
    lists = [(p, send(asha, "GET", p).text) for m, p in sorted(there) if m == "GET" and "{" not in p]
    check("no list of Asha's has anything of Ben's", lists and not [p for p, text in lists if MARK in text or any(i in text for i in his.values())], [p for p, _ in lists])
    after = state()
    check("nothing of Ben's has changed", before == after and before["feeds"], [t for t in before if before[t] != after[t]])
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
