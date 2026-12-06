"""
test_auto_analyze_deadline.py - what the user gets when the request's time budget runs out part-way through
Auto-Analyze: whatever finished, plus one plain sentence saying it ran out of time. Never a broken or empty result.

Run from the "AST 2.0" folder:   python -m tests.llm.test_auto_analyze_deadline

No model and no key: the model calls are stubs that each "take" 10 seconds on a fake clock, and check the
request deadline the way the real provider layer does.
"""
import json
import types

import plotly.express as px

from llm import resilience as rs
from analysis import auto_analyze_service as aa
from analysis import query_engine as qe
from execution import sandbox_limits as sl

FAIL = []
CSV = b"region,sales\nNorth,100\nSouth,200\nEast,300\nWest,400\n"
STEP = 10.0
now = {"t": 0.0, "calls": 0}

PLAN = json.dumps([{"question": "Total sales?", "metric": "sum of sales", "code": "result = df['sales'].sum()"}])
WRITE = json.dumps([{"id": 1, "finding": "Total sales are 1000.", "action": "Keep selling."}])
CHARTS = "\n".join(f"TITLE: Chart {i}\nSUPPORTS: finding 1\nSPEC: bar of sales by region\n" for i in (1, 2, 3))


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def model_call(text):
    rs.check_deadline()               # what llm_provider._call does before every call
    now["t"] += STEP
    now["calls"] += 1
    return text


def fake_insight_llm(prompt, temperature=0.3):
    # 1st call = the plan, 2nd = the write-up, 3rd = the chart plan
    n = now["calls"]
    return model_call([PLAN, WRITE, CHARTS][n] if n < 3 else CHARTS)


def fake_code_llm(prompt, temperature=0.1, session_id=None):
    return model_call("fig = px.bar(df, x='region', y='sales')")


def fake_sandbox(code, df, include_charts=True, timeout_seconds=20, **kw):
    if "px.bar" in code or "fig" in code:
        return types.SimpleNamespace(success=True, produced=True, error=None, value=px.bar(df, x="region", y="sales"))
    return types.SimpleNamespace(success=True, produced=True, error=None, value=int(df["sales"].sum()))


def run(model_calls_before_deadline):
    now["t"], now["calls"] = 0.0, 0
    rs.set_clock(lambda: now["t"])
    qe.insight_llm, qe.llm_with_fallback, sl.run_sandboxed = fake_insight_llm, fake_code_llm, fake_sandbox
    with rs.request_deadline(STEP * model_calls_before_deadline):
        return aa.run_auto_analyze(CSV, "sales.csv", "s")


def charts_done(r):
    return [c for c in r.get("charts", []) if c.get("resultType") == "chart"]


def main():
    saved = (qe.insight_llm, qe.llm_with_fallback, sl.run_sandboxed)
    try:
        r = run(99)
        check("enough time: 1 finding, 3 charts, no time-out message",
              r["success"] and len(r["insights"]) == 1 and len(charts_done(r)) == 3 and not r.get("chartsError") and not r.get("timedOut"), str(r)[:200])

        r = run(0)
        check("no time at all: a plain failure message, not a crash",
              r["success"] is False and "took too long" in r["error"] and "failed:" not in r["error"], r)

        r = run(1)   # plan done, then the write-up has no time
        check("time out before any finding exists: a plain 'ran out of time' message",
              r["success"] is False and "took too long" in r["error"], r)

        r = run(2)   # findings done, chart plan has no time
        check("time out at chart planning: findings returned", r["success"] and len(r["insights"]) == 1, str(r)[:200])
        check("... with no charts and one plain sentence", r["charts"] == [] and "ran out of time" in str(r.get("chartsError")).lower(), r.get("chartsError"))
        check("... flagged as timed out", r.get("timedOut") is True)

        r = run(4)   # plan, write, chart plan, then ONE chart; the second has no time
        check("time out after the first chart: the finished chart is kept", r["success"] and len(charts_done(r)) == 1, str(r.get("charts"))[:200])
        check("... no error cards for the charts that never started", len(r["charts"]) == 1, [c.get("title") for c in r["charts"]])
        check("... one plain sentence says it ran out of time and how far it got",
              "ran out of time" in str(r.get("chartsError")).lower() and "1 of 3" in str(r.get("chartsError")), r.get("chartsError"))
        check("... the sentence has no technical text", "Exception" not in str(r.get("chartsError")) and "Traceback" not in str(r.get("chartsError")))
        check("... flagged as timed out", r.get("timedOut") is True)

        r = run(5)
        check("time out after two charts: both kept", r["success"] and len(charts_done(r)) == 2 and "2 of 3" in str(r.get("chartsError")), str(r.get("chartsError")))
    finally:
        qe.insight_llm, qe.llm_with_fallback, sl.run_sandboxed = saved
        import time
        rs.set_clock(time.monotonic)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
