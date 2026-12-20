"""
chart_colours.py - colour in a bar chart has to mean something.

The chart-writing instructions ask for one neutral colour (query_engine.CHART_COLOUR_RULES), but a model can ignore an
instruction. This is the check in code that runs on every drawn chart: bars painted in different colours that nothing on
the chart explains become one neutral colour. Colours that carry meaning are left exactly as they are:
  * a legend that splits the bars by another column
  * a colour scale with its bar
  * a highlight of one colour against the rest, when the chart title says what is highlighted
"""
from __future__ import annotations

from analysis.query_engine import NEUTRAL_COLOUR


def _title(fig: dict) -> str:
    title = (fig.get("layout") or {}).get("title") or ""
    return str(title.get("text") or "") if isinstance(title, dict) else str(title)


def _values(v) -> list:
    return list(v) if isinstance(v, (list, tuple)) else []


def _repeats_the_axis(trace: dict) -> bool:
    """A trace holding the one bar it is named after: its legend entry only says again what the axis says."""
    labels = _values(trace.get("y") if trace.get("orientation") == "h" else trace.get("x"))
    return len(labels) == 1 and str(labels[0]) == str(trace.get("name"))


def explain_or_neutral(fig: dict, title: str = "") -> dict:
    """`fig` is a figure as Plotly JSON; it is changed in place and returned. `title`: the card's title, if it has one."""
    bars = [t for t in fig.get("data") or [] if isinstance(t, dict) and t.get("type") == "bar"]
    says_why = "highlight" in f"{title} {_title(fig)}".lower()
    for trace in bars:
        marker = trace.get("marker") or {}
        colours = _values(marker.get("color"))
        named = [c for c in colours if isinstance(c, str)]
        if len(set(named)) > 1 and len(named) == len(colours) and not (says_why and len(set(named)) == 2):
            trace["marker"] = {**marker, "color": NEUTRAL_COLOUR}
    if len(bars) > 1 and len(bars) == len(fig.get("data") or []) and all(_repeats_the_axis(t) for t in bars) and not says_why:
        for trace in bars:
            trace["marker"] = {**(trace.get("marker") or {}), "color": NEUTRAL_COLOUR}
            trace["showlegend"] = False
    return fig
