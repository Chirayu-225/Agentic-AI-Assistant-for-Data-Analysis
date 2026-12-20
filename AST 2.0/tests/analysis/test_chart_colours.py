"""
test_chart_colours.py - colour in a chart means something: asked for in the instructions, and enforced in code.

  * the instruction is there wherever Auto-Analyze plans or writes a chart
  * a question typed by the user keeps exactly the prompt the eval gate recorded
  * whatever the model drew, bars in different colours that nothing explains become one neutral colour, and colours with
    a legend, a colour scale or a highlight named in the title are kept
Run from the "AST 2.0" folder:   python -m tests.analysis.test_chart_colours
"""
from analysis import auto_analyze_service as auto
from analysis import query_engine as qe
from analysis.profiler import build_chart_plan_prompt

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    rules = qe.CHART_COLOUR_RULES
    flat = " ".join(rules.split())
    check("one neutral colour by default", "ONE neutral colour" in flat and qe.NEUTRAL_COLOUR in flat)
    check("no decorative colours", "NEVER give bars different colours for decoration" in flat)
    check("highlight only for a finding, and say why in the title or legend",
          "Highlight ONLY when the finding" in flat and "say why in the chart title" in flat and "legend entry" in flat)
    prompts = {
        "Auto-Analyze chart": qe.build_chart_code_prompt("region, discount", "bar of discount by region"),
        "Auto-Analyze chart, second try": auto._build_chart_repair_prompt("region, discount", "bar", "x = 1", "boom"),
    }
    for name, prompt in prompts.items():
        check(f"{name}: has the colour rules", rules in prompt)
        check(f"{name}: the example code in it is still plain braces", "{'old': 'new'}" in prompt and "{{" not in prompt)
    plan = " ".join(build_chart_plan_prompt("profile", "1. x").split())
    check("the chart plan asks for one neutral colour too", "plan one neutral colour" in plan and "TITLE says why" in plan)
    check("a typed question keeps its recorded prompt", "COLOUR" not in qe.build_analysis_prompt("region", "plot total by region"))

    import json
    import pandas as pd
    import plotly.express as px
    import plotly.graph_objects as go
    from analysis import analysis_service
    df = pd.DataFrame({"discount": ["0%", "5%", "10%"], "margin": [3.0, 5.0, 4.0], "year": ["a", "b", "a"]})

    def drawn(fig):
        out = analysis_service._shape_result(fig)["resultData"]
        return [t.get("marker", {}).get("color") for t in out["data"]], out

    three = go.Figure(go.Bar(x=df["discount"], y=df["margin"], marker_color=["red", "blue", "grey"]))
    colours, _ = drawn(three)
    check("the reported chart: red, blue and grey bars with no legend become one neutral colour", colours == [qe.NEUTRAL_COLOUR], colours)
    colours, out = drawn(px.bar(df, x="discount", y="margin", color="discount"))
    check("a colour per bar that only repeats the axis goes too, with its legend",
          set(colours) == {qe.NEUTRAL_COLOUR} and not any(t["showlegend"] for t in out["data"]), colours)
    colours, out = drawn(px.bar(df, x="discount", y="margin", color="year"))
    check("a legend for another column is kept", len(set(colours)) == 2 and all(t["showlegend"] for t in out["data"]), colours)
    scale = px.bar(df, x="discount", y="margin", color="margin")
    check("a colour scale is kept", drawn(scale)[1]["data"][0]["marker"] == json.loads(scale.to_json())["data"][0]["marker"])
    two = ["#7C8BA1", "#0D9488", "#7C8BA1"]
    marked = go.Figure(go.Bar(x=df["discount"], y=df["margin"], marker_color=two))
    check("a highlight nobody explains is not", drawn(marked)[0] == [qe.NEUTRAL_COLOUR], drawn(marked)[0])
    marked.update_layout(title="Margin by discount (highlighted: best margin)")
    check("a highlight explained in the title is", drawn(marked)[0] == [two], drawn(marked)[0])
    colours, _ = drawn(px.bar(df, x="discount", y="margin"))
    check("a plain chart is untouched", len(colours) == 1 and isinstance(colours[0], str) and colours[0] != qe.NEUTRAL_COLOUR, colours)
    pie = drawn(px.pie(df, names="discount", values="margin"))[1]
    check("a pie chart is untouched", pie["data"][0]["type"] == "pie" and qe.NEUTRAL_COLOUR not in json.dumps(pie))
    print("\nThe instruction as the model sees it:\n" + rules)
    print("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}")
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
