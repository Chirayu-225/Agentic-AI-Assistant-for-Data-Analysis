"""
test_chart_layout.py - every drawn chart is laid out to be read in a card (analysis/chart_layout.py).

Checked, on figures as Plotly JSON:
  * month axis: text months ("Jul 2025", "2025-07", "05/2025", "May-25"), YYYYMM numbers, packed integer arrays and month-start
    or month-end dates become real months in calendar order; the values that go with them (y, text, colours) move with them;
    month names alone are put in calendar order; daily dates and ordinary words are left alone
  * legend below the plot, in a row, with nothing left at the right
  * long titles wrap, at most three lines, and ask for room above the plot; a short title is left on one line
  * numbers on bars: 1029490.8, 482315.29 and 0.2 read "1.03M", "482.3K", "0.2"; horizontal, outside the bar; words as
    labels and charts with too many bars are not turned into numbers
  * a category axis with many labels shows only some; month axes show at most ten ticks
  * colours are exactly as the colour check left them (highlight kept, decoration neutralised)
  * the same step runs on the real paths: Auto-Analyze's chart and the answer to a typed question
Run from the "AST 2.0" folder:   python -m tests.analysis.test_chart_layout
"""
import copy
import json
import sys
import types

import pandas as pd
import plotly.express as px

for _name in ("streamlit", "groq"):          # llm_provider needs them at import; the model is replaced below
    try:
        __import__(_name)
    except ImportError:
        _m = types.ModuleType(_name)
        _m.cache_data = lambda *a, **k: (lambda f: f)
        _m.Groq = object
        sys.modules[_name] = _m

from analysis import analysis_service as svc
from analysis import auto_analyze_service as auto
from analysis import query_engine as qe
from analysis.chart_colours import explain_or_neutral
from analysis.chart_layout import MAX_LABELLED_BARS, _plain, finish_chart, short_number, tidy_layout

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:260]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def fig_of(figure):
    return json.loads(figure.to_json())


def bars(x, y, **kw):
    return fig_of(px.bar(x=x, y=y, **kw))


def main():
    print("== numbers ==")
    want = {1029490.8: "1.03M", 482315.29: "482.3K", 0.2: "0.2", 48200: "48,200", 999999: "1M", 1234.56: "1,235", 12.345: "12.3", 0.0: "0",
            -1500000: "-1.5M", 2_500_000_000: "2.5B", 150.5: "151", 0.256: "0.26", 100000: "100K"}
    got = {v: short_number(v) for v in want}
    check("short numbers: 1029490.8, 482315.29 and 0.2 and others", got == want, got)
    check("never scientific notation", not any("e" in s.lower() for s in got.values()))
    check("things that are not numbers are not made up", short_number(None) == "" and short_number("n/a") == "n/a" and short_number(float("nan")) == "nan")

    print("\n== month axis ==")
    for label, x in {"Mon YYYY": ["Aug 2025", "Jul 2025", "Jun 2025", "May 2025"], "YYYY-MM": ["2025-08", "2025-05", "2025-07", "2025-06"],
                     "MM/YYYY": ["08/2025", "05/2025", "07/2025", "06/2025"], "Mon-YY": ["Aug-25", "May-25", "Jul-25", "Jun-25"],
                     "Month YYYY": ["August 2025", "May 2025", "July 2025", "June 2025"], "YYYYMM text": ["202508", "202505", "202507", "202506"],
                     "YYYYMM numbers": [202508, 202505, 202507, 202506], "month starts": ["2025-08-01T00:00:00", "2025-05-01T00:00:00", "2025-07-01T00:00:00", "2025-06-01T00:00:00"],
                     "month ends": ["2025-08-31", "2025-05-31", "2025-07-31", "2025-06-30"]}.items():
        f = finish_chart(bars(x, [8, 7, 6, 5] if label == "Mon YYYY" else [8, 5, 7, 6]))
        d, ax = f["data"][0], f["layout"]["xaxis"]
        check(f"{label}: real months, in order, the numbers with them", d["x"] == ["2025-05-01", "2025-06-01", "2025-07-01", "2025-08-01"] and list(d["y"]) == [5, 6, 7, 8], (d["x"], d["y"]))
        check(f"{label}: a date axis that prints 'Jul 2025'", ax.get("type") == "date" and ax.get("tickformat") == "%b %Y" and ax.get("dtick") == "M1", ax)
    f = finish_chart({"data": [{"type": "bar", "x": ["2025-07", "2025-05"], "y": [1, 2], "text": ["b", "a"], "marker": {"color": ["#0D9488", "#7C8BA1"]}}], "layout": {"title": {"text": "Best month highlighted"}}})["data"][0]
    check("text and colours move with their month", f["x"] == ["2025-05-01", "2025-07-01"] and f["y"] == [2, 1] and f["text"] == ["a", "b"] and f["marker"]["color"] == ["#7C8BA1", "#0D9488"], f)
    packed = bars([5, 6, 7, 8], [1, 2, 3, 4])
    check("plain month numbers with no 'month' title are left alone", finish_chart(copy.deepcopy(packed))["data"][0]["x"] == packed["data"][0]["x"])
    many = [f"{2023 + i // 12}-{i % 12 + 1:02d}" for i in range(30)]
    f = finish_chart(bars(many[::-1], list(range(30))))
    check("30 months: sorted, and ticks every 3 months (at most ten)", f["data"][0]["x"][0] == "2023-01-01" and f["data"][0]["x"][-1] == "2025-06-01" and f["layout"]["xaxis"]["dtick"] == "M3", f["layout"]["xaxis"])
    f = finish_chart(bars(many[:12], list(range(12))))
    check("12 months: every second month", f["layout"]["xaxis"]["dtick"] == "M2")
    two = fig_of(px.bar(pd.DataFrame({"m": ["Jun 2025", "May 2025", "Jun 2025", "May 2025"], "r": ["N", "N", "S", "S"], "v": [1, 2, 3, 4]}), x="m", y="v", color="r"))
    f = finish_chart(two)
    check("two traces: both in calendar order", all(t["x"] == ["2025-05-01", "2025-06-01"] for t in f["data"]) and [list(t["y"]) for t in f["data"]] == [[2, 1], [4, 3]], [t["y"] for t in f["data"]])
    f = finish_chart(bars(["March", "January", "February"], [3, 1, 2]))
    check("month names alone: calendar order", f["data"][0]["x"] == ["January", "February", "March"] and f["layout"]["xaxis"]["categoryarray"] == ["January", "February", "March"], f["data"][0]["x"])
    f = finish_chart(bars([3, 1, 2], [3, 1, 2], labels={"x": "Month"}))
    check("month numbers under a 'Month' title: names in calendar order", f["data"][0]["x"] == ["Jan", "Feb", "Mar"], f["data"][0]["x"])
    for label, x in {"daily dates": ["2025-07-02", "2025-07-01", "2025-07-09"], "words": ["North", "South", "West"], "plain numbers": [3, 1, 2], "one month": ["2025-07"]}.items():
        before = copy.deepcopy(bars(x, list(range(len(x)))))
        f = finish_chart(copy.deepcopy(before))
        check(f"{label}: left as drawn", f["data"][0]["x"] == before["data"][0]["x"] and f["layout"]["xaxis"].get("type") == before["layout"]["xaxis"].get("type"))
    odd = {"data": [{"type": "bar", "x": {"dtype": "i4", "bdata": "!!not base64!!"}, "y": None, "text": 5}, None, "x"], "layout": None}
    check("an odd figure does not cost the chart", isinstance(tidy_layout(odd), dict) and tidy_layout({}) == {"layout": {"xaxis": {"automargin": True}, "yaxis": {"automargin": True}}}, tidy_layout({}))
    check("not even a figure: returned as it came", tidy_layout("x") == "x" and tidy_layout(None) is None)

    print("\n== legend ==")
    split = fig_of(px.bar(pd.DataFrame({"m": ["a", "b", "a", "b"], "r": ["N", "N", "S", "S"], "v": [1, 2, 3, 4]}), x="m", y="v", color="r"))
    lg = finish_chart(copy.deepcopy(split))["layout"]["legend"]
    check("below the plot, in a row, centred", lg.get("orientation") == "h" and lg.get("y") == 0 and lg.get("yanchor") == "bottom" and lg.get("yref") == "container" and lg.get("x") == 0.5 and lg.get("xanchor") == "center", lg)
    check("the legend's own title stays, beside the entries", lg.get("title", {}).get("text") == "r" and lg["title"]["side"] == "left", lg)
    check("one trace has no legend to move", "orientation" not in (finish_chart(bars(["a", "b"], [1, 2]))["layout"].get("legend") or {}))
    off = copy.deepcopy(split)
    off["layout"] = {**off["layout"], "showlegend": False}
    check("a legend switched off stays off", "orientation" not in (finish_chart(off)["layout"].get("legend") or {}))
    pie = fig_of(px.pie(names=["a", "b", "c"], values=[1, 2, 3]))
    check("a pie's legend goes below too", finish_chart(pie)["layout"].get("legend", {}).get("orientation") == "h")

    print("\n== titles ==")
    long_title = "Total Sales by Region and Month: how each of the three regions compares across the first half of the year"
    t = finish_chart(bars(["a", "b"], [1, 2], title=long_title))["layout"]["title"]
    lines = t["text"].split("<br>")
    check("a long title wraps into lines that fit", 2 <= len(lines) <= 3 and all(len(l) <= 46 for l in lines) and " ".join(lines) == long_title, lines)
    check("... and asks for room above the plot", t["automargin"] is True and t["yref"] == "paper" and t["yanchor"] == "bottom" and t["xanchor"] == "left", t)
    t = finish_chart(bars(["a", "b"], [1, 2], title="x" * 10 + " " + "word " * 60))["layout"]["title"]
    check("an enormous title is cut to three lines with an ellipsis", len(t["text"].split("<br>")) <= 3 and t["text"].endswith("…"), t["text"])
    t = finish_chart(bars(["a", "b"], [1, 2], title="Total Sales by Month"))["layout"]["title"]
    check("a short title stays on one line and uses the margin it has", t["text"] == "Total Sales by Month" and t["automargin"] is False, t)
    check("a title the model already broke is kept", finish_chart(bars(["a", "b"], [1, 2], title="One<br>Two"))["layout"]["title"]["text"] == "One<br>Two")
    check("no title: none added", "title" not in finish_chart(bars(["a", "b"], [1, 2]))["layout"] or not finish_chart(bars(["a", "b"], [1, 2]))["layout"]["title"].get("text"))

    print("\n== bar labels ==")
    f = finish_chart(bars(["a", "b", "c"], [1029490.8, 482315.29, 0.2], text_auto=True))["data"][0]
    check("1029490.8, 482315.29 and 0.2 become short labels", list(f["text"]) == ["1.03M", "482.3K", "0.2"], f.get("text"))
    check("horizontal, outside the bar, not cut off at the edge", f["textposition"] == "outside" and f["textangle"] == 0 and f["cliponaxis"] is False and "texttemplate" not in f, f)
    f = finish_chart(bars(["a", "b"], [1, 2], text=[1029490.8, 0.2]))["data"][0]
    check("numbers given as text are shortened", list(f["text"]) == ["1.03M", "0.2"], f.get("text"))
    h = finish_chart(fig_of(px.bar(x=[482315.29, 48200], y=["a", "b"], orientation="h", text_auto=True)))["data"][0]
    check("horizontal bars: the labels come from the length of the bar", list(h["text"]) == ["482.3K", "48,200"] and h["textangle"] == 0, h.get("text"))
    f = finish_chart(bars(["a", "b"], [1, 2], text=["North", "South"]))["data"][0]
    check("words as labels are left alone", list(f["text"]) == ["North", "South"] and f.get("textposition") != "outside", f)
    n = MAX_LABELLED_BARS + 1
    f = finish_chart(bars([f"c{i}" for i in range(n)], list(range(1, n + 1)), text_auto=True))["data"][0]
    check(f"more than {MAX_LABELLED_BARS} bars: no labels to collide (the hover has the values)", "text" not in f and "texttemplate" not in f, f.get("text"))
    f = finish_chart(bars(["a", "b"], [5, 6]))["data"][0]
    check("a chart without labels gets none", "text" not in f or not any(f.get("text") or []))
    check("the numbers themselves are not touched", _plain(finish_chart(bars(["a", "b"], [1029490.8, 482315.29], text_auto=True))["data"][0]["y"]) == [1029490.8, 482315.29])

    print("\n== ticks ==")
    words = [f"Product number {i}" for i in range(30)]
    ax = finish_chart(bars(words, list(range(30))))["layout"]["xaxis"]
    check("30 labels: every third, never all of them", ax["type"] == "category" and ax["dtick"] == 3 and ax["tickmode"] == "linear", ax)
    ax = finish_chart(bars(words[:8], list(range(8))))["layout"]["xaxis"]
    check("8 labels: all of them, rotation left to Plotly", "dtick" not in ax and ax["automargin"] is True and "tickangle" not in ax, ax)
    ax = finish_chart(bars(["2025-01-0%d" % i for i in range(1, 10)] * 2, list(range(18))))["layout"]["xaxis"]
    check("daily dates are never thinned by count", "dtick" not in ax)
    check("every axis gets room for its labels", finish_chart(bars(["a", "b"], [1, 2]))["layout"]["yaxis"]["automargin"] is True)

    print("\n== colours ==")
    cases = {
        "decoration -> neutral": fig_of(px.bar(x=["a", "b", "c"], y=[1, 2, 3], color=["a", "b", "c"], color_discrete_sequence=["#111111", "#222222", "#333333"])),
        "highlight kept": {"data": [{"type": "bar", "x": ["Jul 2025", "May 2025", "Jun 2025"], "y": [3, 1, 2], "marker": {"color": ["#0D9488", "#7C8BA1", "#7C8BA1"]}}], "layout": {"title": {"text": "Best month highlighted"}}},
        "legend kept": fig_of(px.bar(pd.DataFrame({"m": ["a", "b", "a", "b"], "r": ["N", "N", "S", "S"], "v": [1, 2, 3, 4]}), x="m", y="v", color="r", color_discrete_sequence=["#0D9488", "#7C8BA1"])),
    }
    for label, f in cases.items():
        only_colours = explain_or_neutral(copy.deepcopy(f), "")
        both = finish_chart(copy.deepcopy(f), "")
        same = [(t.get("marker") or {}).get("color") for t in only_colours["data"]]
        after = [(t.get("marker") or {}).get("color") for t in both["data"]]
        if label == "highlight kept":                 # the points are reordered with their months: the same colours, the same way
            order = sorted(range(3), key=lambda i: ["May 2025", "Jun 2025", "Jul 2025"].index(cases[label]["data"][0]["x"][i]))
            same = [[same[0][i] for i in order]]
        check(f"{label}: colours exactly as the colour check left them", same == after, (same, after))
    check("the highlight is still the highlight colour", finish_chart(copy.deepcopy(cases["highlight kept"]), "")["data"][0]["marker"]["color"] == ["#7C8BA1", "#7C8BA1", "#0D9488"])

    print("\n== on the real paths ==")
    df = pd.DataFrame({"Order Date": pd.to_datetime(["2025-05-03", "2025-05-20", "2025-06-11", "2025-07-01", "2025-07-15", "2025-08-09"]), "Sales": [100.5, 200, 150.25, 300, 120, 90]})
    code = ("df['Month'] = df['Order Date'].dt.strftime('%b %Y')\n"
            "m = df.groupby('Month', as_index=False)['Sales'].sum()\n"
            "result = px.bar(m, x='Month', y='Sales', text_auto=True, title='Total Sales by Month')")
    qe.llm_with_fallback = lambda prompt, temperature=0.1, session_id="": code
    r = auto._run_one_chart({"title": "Total Sales by Month", "supports": "1", "spec": "bar of sales by month"}, "Order Date, Sales", df, "s1")
    d = r["resultData"]["data"][0] if r["resultType"] == "chart" else {}
    check("Auto-Analyze: months in order, as dates, with short labels", d.get("x") == ["2025-05-01", "2025-06-01", "2025-07-01", "2025-08-01"] and list(d.get("text", [])) == ["301", "150", "420", "90"]
          and r["resultData"]["layout"]["xaxis"]["type"] == "date", (r["resultType"], d.get("x"), d.get("text")))
    check("... and its sales are the right sales, in the same order", [round(v, 2) for v in d.get("y", [])] == [300.5, 150.25, 420.0, 90.0], d.get("y"))
    shaped = svc._shape_result(px.bar(pd.DataFrame({"m": ["Jul 2025", "May 2025"], "v": [2, 1]}), x="m", y="v"))
    check("a typed question's chart goes through it too", shaped["resultType"] == "chart" and shaped["resultData"]["data"][0]["x"] == ["2025-05-01", "2025-07-01"], shaped)
    check("(a chart that could not be drawn is still the unchanged 'Redo analysis' card)", auto._failed_chart({"title": "t", "why": "1"}, {"spec": "s"}, "boom", "code")
          == {"title": "t", "why": "1", "resultType": "error", "resultData": None, "error": None, "failed": True, "spec": "s"})

    print()
    if FAIL:
        print(f"DONE - {len(FAIL)} FAILURE(S): {FAIL}")
        sys.exit(1)
    print("DONE - all checks passed.")


if __name__ == "__main__":
    main()
