"""
test_why.py - "why did it change" and the forecast on the page of a metric (step W1 of docs/design/phase-2.md, section 5). No AI.

  * the figures of the page are those of the calculations (tests/metrics/planted.py, worked out by hand) and of the forecast
  * what looks wrong in the data is said first, and only when it is there
  * a case that has no honest answer gives a reason and no figure
  * no sentence says what caused a change

Run from the "AST 2.0" folder:   python -m tests.monitoring.test_why
"""
import contextlib
import io
import json
import re

import numpy as np
import pandas as pd

from tests.metrics import planted
from tests.support import checks, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
CAUSE = re.compile(r"\b(because|cause[ds]?|due to|led to|drove|driven|thanks to|reason|contributed|responsible|explains?)\b", re.I)


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:1200]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from llm import llm_provider
    from metrics import forecast, unusual, values
    from storage import datasets, versions
    asked = []
    llm_provider._call_groq = llm_provider._call_fallback = lambda *a, **k: asked.append(1) or "[]"
    asha = signed.client(api)
    root = signed.database().connect("ast_owner", autocommit=True)
    near = lambda a, b: a is not None and abs(a - b) < 1e-9
    said: list = []

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def table(name, df, column, upto):
        url = send(asha, "POST", "/upload", data=df.to_csv(index=False).encode(), headers={"x-filename": name + ".csv"})["url"]
        send(asha, "POST", "/profile", {"fileUrl": url, "filename": name + ".csv"})
        dataset = next(d["id"] for d in send(asha, "GET", "/datasets")["datasets"] if d["name"] == name + ".csv")
        return send(asha, "POST", "/feeds", {"name": name, "datasetId": dataset, "dateColumn": column, "completeTo": upto})["feed"]["id"], dataset

    def metric(feed, name, agg, column=None, **more):
        got = send(asha, "POST", "/metrics", {"feedId": feed, "name": name, "definition": {"calculation": {"agg": agg, "column": column}, **more}})
        with contextlib.redirect_stdout(io.StringIO()):
            checks.do()
        return got["metric"]["id"]

    def why(m, **q):
        got = send(asha, "GET", f"/metrics/{m}/why?" + "&".join(f"{k}={v}" for k, v in q.items()))
        said.append(json.dumps(got, ensure_ascii=False))
        return got.get("why") or got

    print("== the planted change ==")
    sales, _ = table("Sales", planted.sales(), "order_date", "2026-12-13")
    paid = {"filters": [{"column": "status", "op": "=", "value": "paid"}], "splits": ["region"], "unit": "₹"}
    net = metric(sales, "Net revenue", "sum", "amount", **paid)
    got = why(net)
    page = send(asha, "GET", f"/metrics/{net}")["series"]["values"]
    check("the two values are the ones on the page", [(got[k]["value"], got[k]["rows"]) for k in ("before", "after")] == [(v["value"], v["rows"]) for v in page[-2:]] == [(400, 5), (290, 4)], got)
    parts = {g["name"]: g["part"] for g in got["splits"][0]["groups"]}
    check("the parts are the ones that were planted, the largest first", parts == planted.SALES["parts"] and [g["name"] for g in got["splits"][0]["groups"]][:2] == ["South", "West"], parts)
    check("... with what is new and what ended", {g["name"]: g["state"] for g in got["splits"][0]["groups"] if g["state"] != "both"} == {"East": "new", "West": "ended"})
    check("in words", got["sentence"] == "Net revenue fell by 27.5% in the week of 7 Dec 2026: from ₹400 in the week of 30 Nov 2026 to ₹290." and got["splits"][0]["sentence"] == "By region, the largest part is South: −₹110 of −₹110.", (got["sentence"], got["splits"][0]["sentence"]))
    check("the page always says what this is not", got["note"] == "This shows where the change is, not what caused it.")
    check("the row without a date is named", [d["code"] for d in got["data"]] == ["no_date"], got["data"])

    prices, _ = table("Prices", planted.prices(), "day", "2026-11-30")
    average = metric(prices, "Average price", "avg", "price", splits=["product"])
    got = why(average, period="month")
    groups = {g["name"]: g for g in got["splits"][0]["groups"]}
    check("an average that falls by the mix alone: no group changed itself", near(got["before"]["value"], 6) and near(got["after"]["value"], 4) and all(near(groups[k]["itself"], 0) and near(groups[k]["size"], -1) for k in ("pen", "lamp")), groups)
    middle = metric(prices, "Median price", "median", "price", splits=["product"])
    got = why(middle, period="month")
    check("a median: groups side by side, and nothing is called a part", got["splits"][0]["addsUp"] is False and all(g["part"] is None for g in got["splits"][0]["groups"]) and "do not add up" in got["splits"][0]["sentence"], got["splits"])

    print("\n== many groups, two splits ==")
    rows = [("2026-11-30", f"g{i:02}", "a" if i % 2 else "b", 100 + i) for i in range(20)] + [("2026-12-07", f"g{i:02}", "a" if i % 2 else "b", 100 + i + (i if i % 2 else -i)) for i in range(20)]
    many, _ = table("Many", pd.DataFrame(rows, columns=["day", "shop", "kind", "amount"]).assign(note=range(40)), "day", "2026-12-13")
    total = metric(many, "Total", "sum", "amount", splits=["shop", "kind"])
    got = why(total)
    one = next(s for s in got["splits"] if s["column"] == "shop")
    check("eight groups are shown, and the others are one part, so that it still adds up", len(one["groups"]) == 8 and one["others"]["count"] == 12 and near(sum(g["part"] for g in one["groups"]) + one["others"]["part"], got["after"]["value"] - got["before"]["value"]), one)
    check("the split whose three largest groups hold the most comes first", [s["column"] for s in got["splits"]] == ["kind", "shop"] and got["splits"][0]["share"] > got["splits"][1]["share"])

    print("\n== is it the data? ==")
    rng = np.random.default_rng(3)
    weeks = [(pd.Timestamp("2026-07-06") + pd.Timedelta(weeks=w)) for w in range(20)]
    rows = [((w + pd.Timedelta(days=int(d))).strftime("%Y-%m-%d"), r, round(float(rng.normal(50, 5)), 2), "x", i * 100 + d) for i, w in enumerate(weeks) for d in range(7) for r in ("North", "South")][:-2 * 7 * 0 or None]
    extra = i_extra = [((weeks[n] + pd.Timedelta(days=1)).strftime("%Y-%m-%d"), "North", 50.0, "x", 9000 + n * 10 + k) for n in range(19) for k in range(n % 3)]
    clean = pd.DataFrame(rows + extra, columns=["day", "region", "amount", "note", "no"])
    fine, _ = table("Fine", clean, "day", "2026-11-22")
    quiet = why(metric(fine, "Amount", "sum", "amount", splits=["region"]))
    check("nothing is wrong: nothing is said", quiet["data"] == [], quiet["data"])
    bad = clean.copy()
    last = bad["day"] >= "2026-11-16"
    bad.loc[bad[last].index[:5], "amount"] = None
    bad = pd.concat([bad, *[bad[last]] * 3])
    worse, dataset = table("Worse", bad, "day", "2026-11-22")
    m = metric(worse, "Amount 2", "sum", "amount", splits=["region"])
    codes = {d["code"]: d["text"] for d in why(m)["data"]}
    check("four times the rows, copies and blanks: each is said", set(codes) == {"rows", "repeated", "blank"}, codes)
    check("... with figures", "The week of 16 Nov 2026 has 56 rows" in codes["rows"] and "42 rows are exact copies" in codes["repeated"] and "amount is blank in 36%" in codes["blank"], codes)
    from monitoring.why import _spellings
    names = pd.Series(["North", "South", None, "N. York", "north ", "N York", "East", "South", None, "-"])
    known = pd.Series([True] * 4 + [False] * 6)
    check("a new spelling of a known value, and nothing that is only new", _spellings(names, known, ~known) == ["“N York” beside “N. York”", "“north ” beside “North”"] and _spellings(pd.Series([1, 2]), known[:2], ~known[:2]) == [], _spellings(names, known, ~known))
    d = send(asha, "GET", f"/metrics/{m}")["metric"]
    send(asha, "PATCH", f"/metrics/{m}", {"version": 1, "name": d["name"], "definition": {**d["definition"], "unit": "€", "calculation": {"agg": "avg", "column": "amount"}}})
    versions.add(asha.user_id, dataset, bad.assign(day=pd.to_datetime(bad["day"]), amount=bad["amount"].fillna(0)), "fill")
    codes = {d["code"]: d["text"] for d in why(m)["data"]}
    check("a changed definition and a cleaned file are said", "The definition was changed on" in codes.get("definition", "") and "changed in the app 1 time" in codes.get("cleaned", ""), codes)

    print("\n== no honest answer ==")
    none = [why(net, start="2026-11-30"), why(net, start="2030-01-07"), why(net, start="2026-12-08"), why(net, against="year")]
    check("nothing to compare with, not in the data, no Monday, no year before: a reason and no figure", all(x.get("success") is False and x["error"] and "why" not in x for x in none), none)
    real = values.plan_verify.verify
    values.plan_verify.verify = lambda *a: type("V", (), {"status": "mismatch"})()
    got = why(net)
    values.plan_verify.verify = real
    check("the groups cannot be verified: withheld, with the reason", "withheld" in got["splits"][0] and "groups" not in got["splits"][0] and got["after"]["value"] == 290, got["splits"])
    real_in = values.in_groups

    def other(*a):
        groups, whole = real_in(*a)
        return ({k: {n: ((v[0] or 0) * 2, v[1]) for n, v in g.items()} for k, g in groups.items()}, {k: (v[0] * 2, v[1]) for k, v in whole.items()})
    values.in_groups = other
    got = why(net)
    values.in_groups = real_in
    check("the groups come to another value than the one above: withheld", "do not come to the value above" in got["splits"][0].get("withheld", ""), got["splits"])
    ratio = metric(prices, "Ratio", "sum", "price", dividedBy={"agg": "count_distinct", "column": "product"}, splits=["product"])
    check("a ratio whose lower number does not add up: side by side", why(ratio, period="month")["splits"][0]["addsUp"] is False)
    check("somebody else's metric and none at all: the same answer", (lambda a, b: a == b and a["success"] is False)(send(asha.another("ben"), "GET", f"/metrics/{net}/why"), send(asha, "GET", "/metrics/00000000-0000-0000-0000-000000000000/why")))

    print("\n== forecast ==")
    ahead = lambda m, period="week": send(asha, "GET", f"/metrics/{m}/forecast?period={period}")
    got = ahead(net)["forecast"]
    check("two weeks are too few: a reason, no figure", "at least 23" in got["why"] and "steps" not in got, got)
    series = [100 + 5 * i + float(e) for i, e in enumerate(rng.normal(0, 2, 40))]
    long, _ = table("Long", pd.DataFrame({"day": [(pd.Timestamp("2026-03-02") + pd.Timedelta(weeks=i)).strftime("%Y-%m-%d") for i in range(40)], "amount": series, "kind": ["a", "b"] * 20}), "day", "2026-12-06")
    grows = metric(long, "Grows", "sum", "amount")
    got = ahead(grows)["forecast"]
    said.append(json.dumps(got))
    want = forecast.ahead([v["value"] for v in send(asha, "GET", f"/metrics/{grows}")["series"]["values"]], "week")
    check("the figures are those of the calculation", [(s["value"], s["low"], s["high"]) for s in got["steps"]] == [(s.value, s.low, s.high) for s in want.steps] and got["steps"][0]["name"] == "week of 7 Dec 2026", (got, want))
    check("it says how it was made, how far it was off, and what it assumes", "Method: the average step goes on." in got["sentence"] and "off by" in got["sentence"] and got["assumes"] == forecast.ASSUMES, got)
    falls = pd.DataFrame({"day": [(pd.Timestamp("2026-03-02") + pd.Timedelta(weeks=i)).strftime("%Y-%m-%d") for i in range(40) for _ in range(max(1, 41 - i))]}).assign(n=1)
    down, _ = table("Falls", falls, "day", "2026-12-06")
    got = ahead(metric(down, "Rows", "count"))["forecast"]
    check("a number of rows never goes below 0", all(s["low"] >= 0 and s["value"] >= 0 for s in got["steps"]), got)

    print("\n== words ==")
    found = {m.group(0) for text in said for m in CAUSE.finditer(text.replace("This shows where the change is, not what caused it.", ""))}
    check("no sentence of the page says what caused a change", not found, found)
    check("no AI was asked", not asked)
    viewer_team = signed.team("Sales", asha="owner", cleo="viewer")
    check("nothing was written by looking", root.execute("SELECT count(*) FROM results").fetchone()[0] == 0 and viewer_team)
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
