"""
test_chart_blanks.py - a scatter chart with a trend line still draws when the plotted columns have blanks.

np.polyfit over a column with blanks returns NaN coefficients, so the trend line is NaN everywhere. The sandbox now
leaves the blank pairs out of the FIT (every chart, not one), and a trace built with go.Scatter can be added to a
figure. The data shown in the chart is not changed, and the figure's blocked methods stay blocked.

Also checked, through the real sandbox worker:
  * model code that asks for trendline="ols" draws without statsmodels, or becomes the neutral "Redo analysis" card
  * when a chart fails, the full error and the code are written to the server log and neither is in the response

Run: python -m tests.execution.test_chart_blanks
"""
import contextlib
import io
import json
import math

import numpy as np
import pandas as pd

from execution.sandbox import safe_exec
from execution.sandbox_proxy import build_safe_namespace, unwrap_result

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def frame():
    df = pd.DataFrame({"unit_price": np.linspace(5, 100, 40), "amount": np.linspace(10, 400, 40)})
    df.loc[[3, 9, 20], "amount"] = np.nan          # 'amount' has blanks, as in the reported chart
    df.loc[[5], "unit_price"] = np.nan
    return df


def run(code, df):
    ns = build_safe_namespace(df.copy())
    ok, err = safe_exec(code, ns)
    return ok, err, unwrap_result(ns.get("result"))


def one_chart(model_code, df):
    """The real chart runner and the real sandbox; only the model is a stub. -> (response entry, server log)."""
    from analysis import auto_analyze_service as aa
    from analysis import query_engine as qe

    real = qe.llm_with_fallback
    qe.llm_with_fallback = lambda prompt, temperature=0.1, session_id="": model_code
    raw = io.BytesIO()
    log = io.TextIOWrapper(raw, encoding="cp1252", newline="")     # a redirected Windows log
    try:
        with contextlib.redirect_stdout(log):
            card = aa._run_one_chart({"title": "Price vs Amount \u2192 trend", "supports": "1", "spec": "scatter"},
                                     "unit_price, amount, region", df, "s")
        log.flush()
    finally:
        qe.llm_with_fallback = real
    return card, raw.getvalue().decode("cp1252")


def ols_and_logging():
    df = frame()
    df["region"] = ["north", "south"] * 20
    df["day"] = pd.date_range("2025-01-01", periods=len(df))

    ols = "fig = px.scatter(df, x='unit_price', y='amount', trendline='ols')\nresult = fig"
    card, log = one_chart(ols, df)
    check('trendline="ols": the chart draws', card.get("resultType") == "chart", log[-600:])
    if card.get("resultType") == "chart":
        fig = run(ols, df)[2]
        keep = df["unit_price"].notna() & df["amount"].notna()
        m, b = np.polyfit(df["unit_price"][keep], df["amount"][keep], 1)
        xs, ys = np.asarray(fig.data[1].x, float), np.asarray(fig.data[1].y, float)
        check("... with the least-squares line of the rows that have both values",
              len(fig.data) == 2 and np.allclose(ys, m * xs + b), str(ys[:3]))

    ok, err, fig = run("result = px.scatter(df, x='unit_price', y='amount', color='region', trendline='ols')", df)
    check("ols with a colour column: one line per group, in the group's colour",
          ok and [t.mode for t in fig.data].count("lines") == 2
          and fig.data[2].line.color == fig.data[0].marker.color, err)
    ok, err, fig = run("result = px.scatter(df, x='day', y='amount', trendline='ols')", df)
    check("ols over dates draws a finite line", ok and bool(np.isfinite(np.asarray(fig.data[1].y, float)).all()), err)

    for label, code in (("ols over text x", "result = px.scatter(df, x='region', y='amount', trendline='ols')"),
                        ("an ols option that is not supported",
                         "result = px.scatter(df, x='unit_price', y='amount', trendline='ols', trendline_scope='overall')")):
        card, log = one_chart(code, df)
        check(f"{label}: the neutral card, never a chart without its line",
              card.get("failed") is True and not card.get("error") and not card.get("code"), str(card)[:200])

    marker = "boom-marker-4711"
    code = f"# note \u2192 \u2265\nresult = float('{marker}')"
    card, log = one_chart(code, df)
    message = f"could not convert string to float: '{marker}'"
    check("failed chart: the full error is written to the server log", f"could not be drawn: {message}" in log, log[-600:])
    check("... with the code that failed, even with characters the log cannot encode",
          f"result = float('{marker}')" in log and "\\u2192" in log, log[-600:])
    text = json.dumps(card)
    check("... and neither the error nor the code is in the response",
          card.get("failed") is True and marker not in text and "convert" not in text, text)


def main():
    df = frame()

    # 1. the fit itself
    ok, err, coef = run("result = list(np.polyfit(df['unit_price'], df['amount'], 1))", df)
    check("polyfit with blanks runs", ok, err)
    check("... and its coefficients are finite", ok and all(math.isfinite(float(c)) for c in coef), str(coef))
    xs, ys = df["unit_price"], df["amount"]
    keep = xs.notna() & ys.notna()
    want = np.polyfit(xs[keep], ys[keep], 1)
    check("... and equal the fit over the rows with both values", ok and np.allclose(coef, want), f"{coef} vs {want}")

    ok, err, coef = run("result = list(np.polyfit(df['unit_price'].to_numpy(), df['amount'].to_numpy(), 1))", df)
    check("polyfit on plain arrays with blanks is finite too", ok and all(math.isfinite(float(c)) for c in coef), err)

    ok, err, coef = run("result = list(np.polyfit([1.0, 2.0, 3.0, 4.0], [2.0, 4.0, 6.0, 8.0], 1))", df)
    check("polyfit without blanks is unchanged", ok and np.allclose(coef, [2.0, 0.0]), str(coef))

    # 2. the whole chart: scatter + a trend line built from the fit
    code = (
        "fig = px.scatter(df, x='unit_price', y='amount', title='Unit Price vs Order Amount')\n"
        "m, b = np.polyfit(df['unit_price'], df['amount'], 1)\n"
        "xs = np.linspace(df['unit_price'].min(), df['unit_price'].max(), 20)\n"
        "fig.add_trace(go.Scatter(x=xs, y=m * xs + b, mode='lines', name='trend'))\n"
        "result = fig\n"
    )
    ok, err, fig = run(code, df)
    check("scatter + trend line with blanks draws", ok, err)
    if ok:
        trend = np.asarray(fig.data[1].y, dtype=float)
        check("... the trend line has no NaN", bool(np.isfinite(trend).all()), str(trend[:3]))
        check("... and the scatter still shows every row (the data is not changed)", len(fig.data[0].x) == len(df))

    code2 = code.replace("fig.add_trace(go.Scatter(x=xs, y=m * xs + b, mode='lines', name='trend'))",
                         "fig.add_scatter(x=xs, y=m * xs + b, mode='lines', name='trend')")
    ok, err, fig = run(code2, df)
    check("fig.add_scatter with a trend from blanks draws finite", ok and bool(np.isfinite(np.asarray(fig.data[1].y, float)).all()), err)

    # 3. the figure wrapper still blocks writing to disk, also on what add_trace returns
    ok, err, _ = run("fig = px.scatter(df, x='unit_price', y='amount')\n"
                     "fig.add_trace(go.Scatter(x=[1], y=[1])).write_html('x.html')\nresult = fig\n", df)
    check("a figure returned by add_trace still cannot be written to disk", not ok and "blocked" in str(err), err)

    ols_and_logging()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
