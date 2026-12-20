"""
test_chart_redo.py - a chart that cannot be drawn becomes a neutral card, and "Redo analysis" redraws that one chart.

Checked:
  * a failed chart carries no error text and no code (the detail goes to the server log only)
  * POST /auto-analyze/chart redraws one chart; a success replaces the card with a normal chart
  * at most 2 redos per chart; after that the card says so and no model call is made
  * the count survives a backend restart, and the file it is kept in holds no file name, title or session id
  * each redo makes real model calls through the daily cap: a spent cap returns the plain cap message and does
    not use up a redo; every redo runs inside the normal request deadline

Run from the "AST 2.0" folder:   python -m tests.api.test_chart_redo
No model and no key: the model and the sandbox are stubs.
"""
import contextlib
import io
import json
import os
import tempfile
import types

os.environ["AUDIT_LOG_PATH"] = os.path.join(tempfile.mkdtemp(prefix="chart_redo_"), "audit.jsonl")
os.environ["LLM_USAGE_PATH"] = os.path.join(tempfile.mkdtemp(prefix="chart_redo_"), "llm_usage.json")
os.environ["CHART_REDO_PATH"] = os.path.join(tempfile.mkdtemp(prefix="chart_redo_"), "chart_redos.json")
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
os.environ["RATE_LIMIT_ENABLED"] = "0"
os.environ.pop("CACHE_ENABLED", None)

import plotly.express as px
from fastapi.testclient import TestClient

import api
from analysis import auto_analyze_service as aa
from analysis import query_engine as qe
from execution import sandbox_limits as sl
from llm import llm_provider as lp
from llm import resilience as rs

os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
api.SERVICE_SECRET = "s3cret-for-tests"
for _k in ("GEMINI_API_KEY", "FALLBACK_LLM_API_KEY", "FALLBACK_LLM_BASE_URL", "REQUEST_DEADLINE_S"):
    os.environ.pop(_k, None)

FAIL = []
H = {"x-service-secret": "s3cret-for-tests"}
CSV = b"unit_price,amount\n5,10\n10,\n15,30\n20,40\n"
api.local_store.load = lambda url: CSV
SECRET_ERROR = "ValueError: Invalid element(s) received for the 'data' property C:\\Users\\x\\worker.py"
state = {"draw": False, "calls": 0, "cap": False, "left": None}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def fake_model(prompt, temperature=0.1, session_id=""):
    state["left"] = rs.remaining()
    if state["cap"]:
        raise lp.DailyLimitReached("The daily AI usage limit for this demo has been reached. It resets at 00:00 UTC.")
    state["calls"] += 1
    return "fig = px.scatter(df, x='unit_price', y='amount')\nresult = fig"


def fake_sandbox(code, df, include_charts=True, timeout_seconds=20, **kw):
    if state["draw"]:
        return types.SimpleNamespace(success=True, produced=True, error=None,
                                     value=px.scatter(df, x="unit_price", y="amount"))
    return types.SimpleNamespace(success=False, produced=False, error=SECRET_ERROR, value=None)


BODY = {"fileUrl": "local://chart-redo", "filename": "orders.csv", "sessionId": "s1",
        "title": "Unit Price vs Order Amount", "spec": "scatter of amount against unit_price with a trend line"}


def main():
    qe.llm_with_fallback, sl.run_sandboxed = fake_model, fake_sandbox
    client = TestClient(api.app)

    # 1. a failed chart is a neutral card
    log = io.StringIO()
    import pandas as pd
    df = pd.DataFrame({"unit_price": [5, 10, 15], "amount": [10, None, 30]})
    with contextlib.redirect_stdout(log):
        card = aa._run_one_chart({"title": BODY["title"], "supports": "1", "spec": BODY["spec"]}, "unit_price, amount",
                                 df, "s0")
    text = json.dumps(card)
    check("failed chart: marked failed, title kept", card.get("failed") is True and card["title"] == BODY["title"], text)
    check("failed chart: no error text, no code, no path in the response",
          not card.get("error") and not card.get("code") and "Invalid element" not in text and "worker.py" not in text, text)
    check("failed chart: carries the spec the redo needs", card.get("spec") == BODY["spec"])
    check("failed chart: the full error is in the server log", "Invalid element" in log.getvalue())

    # 2. a redo that works replaces the card with a normal chart
    state.update(draw=True, calls=0)
    with contextlib.redirect_stdout(io.StringIO()):
        r = client.post("/auto-analyze/chart", json=BODY, headers=H).json()
    check("redo works: the chart comes back drawn", r.get("success") and r["chart"]["resultType"] == "chart"
          and r["chart"].get("resultData"), str(r)[:200])
    check("redo works: one redo used, one left", r.get("redosLeft") == 1, str(r.get("redosLeft")))
    check("redo works: it ran inside the normal request deadline",
          state["left"] is not None and 100 < state["left"] <= rs.default_request_seconds("default"), str(state["left"]))

    # 3. the limit: a second redo that fails, then a third that is refused without a model call
    state.update(draw=False, calls=0)
    with contextlib.redirect_stdout(io.StringIO()):
        r = client.post("/auto-analyze/chart", json=BODY, headers=H).json()
    check("second redo fails: still a neutral card, now with no redos left",
          r.get("success") and r["chart"].get("failed") and r["chart"].get("limitReached") and r.get("redosLeft") == 0,
          str(r)[:200])
    check("second redo: no error text in the response", "Invalid element" not in json.dumps(r))
    state["calls"] = 0
    with contextlib.redirect_stdout(io.StringIO()):
        r = client.post("/auto-analyze/chart", json=BODY, headers=H).json()
    check("third redo: refused, limit reached", r.get("success") and r["chart"].get("limitReached"), str(r)[:200])
    check("third redo: no model call was made", state["calls"] == 0, str(state["calls"]))

    # 3b. a restart does not hand out new redos
    with open(os.environ["CHART_REDO_PATH"], encoding="utf-8") as f:
        stored = f.read()
    check("restart: the counts are on disk, without names or titles",
          json.loads(stored) and not any(x in stored.lower() for x in ("orders", "price", '"s1')), stored)
    aa._redo_counts.clear()
    aa._redo_counts.update(aa._load_redo_counts())          # what a fresh process starts with
    with contextlib.redirect_stdout(io.StringIO()):
        r = client.post("/auto-analyze/chart", json=BODY, headers=H).json()
    check("restart: the used-up chart is still refused", r["chart"].get("limitReached") and state["calls"] == 0, str(r)[:200])
    with open(os.environ["CHART_REDO_PATH"], "w", encoding="utf-8") as f:
        f.write("not json")
    check("restart: a damaged file just starts from zero", len(aa._load_redo_counts()) == 0)

    # 4. the daily cap: the plain cap message, and the redo is not used up
    other = dict(BODY, title="Revenue by Region")
    state.update(cap=True, calls=0)
    with contextlib.redirect_stdout(io.StringIO()):
        r = client.post("/auto-analyze/chart", json=other, headers=H).json()
    check("cap reached: success false with the plain cap message",
          r.get("success") is False and "daily AI usage limit" in str(r.get("error")), str(r)[:200])
    state.update(cap=False, draw=True)
    with contextlib.redirect_stdout(io.StringIO()):
        r = client.post("/auto-analyze/chart", json=other, headers=H).json()
    check("cap reached: the refused attempt did not use up a redo", r.get("redosLeft") == 1, str(r.get("redosLeft")))

    # 5. a redo counts against the daily cap like any other model call (only the provider itself is stubbed)
    real_primary = lp._call_primary
    lp._call_primary = lambda prompt, temperature, model, max_tokens: "result = 1"
    try:
        qe.llm_with_fallback = lp.llm_with_fallback
        before = lp.usage_stats()["calls"]
        with contextlib.redirect_stdout(io.StringIO()):
            client.post("/auto-analyze/chart", json=dict(BODY, title="Units by Month"), headers=H)
        after = lp.usage_stats()["calls"]
    finally:
        lp._call_primary = real_primary
        qe.llm_with_fallback = fake_model
    check("a redo adds its model calls to today's count (the daily cap)", after > before, f"{before} -> {after}")

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
