"""
chart_layout.py - a chart has to be readable in a card, whatever the model drew.

Runs on every drawn chart, right next to the colour check (chart_colours.explain_or_neutral); both are called from
finish_chart(). It changes only how the chart is laid out, never a colour and never a number:
  * month values (text like "Jul 2025" or "2025-07", YYYYMM, month-start dates) become real dates in calendar order,
    shown as "Jul 2025" with as many ticks as fit; month names alone are put in calendar order
  * the legend sits below the plot, in a row, so the plot keeps the full width
  * a long title wraps, and the top margin grows to hold it
  * bar labels are short ("1.03M", "482.3K", "48,200", "0.2"), horizontal, outside the bar; with too many bars the
    labels are left to the hover
  * tick labels get room (automargin); a category axis with many labels shows only some of them

The figure is Plotly JSON (a dict) and is changed in place and returned. A figure this module does not understand is
left as it was: a layout step must never cost a chart.
"""
from __future__ import annotations

import base64
import math
import re
from typing import Any

from analysis.chart_colours import explain_or_neutral

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
_ABBR = {m[:3].lower(): i + 1 for i, m in enumerate(MONTHS)}
_ABBR["sept"] = 9
_FULL = {m.lower(): i + 1 for i, m in enumerate(MONTHS)}

TITLE_WIDTH = 46          # characters per title line: fits a phone-width card too
TITLE_MAX = 130           # longer titles are shortened with an ellipsis, so three lines at most
MAX_MONTH_TICKS = 10
MAX_CATEGORY_TICKS = 12
MAX_LABELLED_BARS = 24

_DTYPES = {"i1": "i1", "u1": "u1", "i2": "<i2", "u2": "<u2", "i4": "<i4", "u4": "<u4", "i8": "<i8", "u8": "<u8", "f4": "<f4", "f8": "<f8"}


# ── numbers ──────────────────────────────────────────────────────────────────
def short_number(v: float) -> str:
    """1029490.8 -> '1.03M', 482315.29 -> '482.3K', 48200 -> '48,200', 0.2 -> '0.2'. Always short, never scientific."""
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) or math.isnan(v) or math.isinf(v):
        return "" if v is None else str(v)
    sign, a = ("-" if v < 0 else ""), abs(float(v))

    def trim(x: float, places: int) -> str:
        s = f"{x:.{places}f}"
        return s.rstrip("0").rstrip(".") if "." in s else s

    if a >= 1e9:
        out = trim(a / 1e9, 2) + "B"
    elif a >= 1e6:
        out = trim(a / 1e6, 2) + "M"
        if out.startswith("1000"):
            out = "1B"
    elif a >= 1e5:
        out = trim(a / 1e3, 1) + "K"
        if out.startswith("1000"):
            out = "1M"
    elif a >= 100:
        out = f"{int(a + 0.5):,}"
    elif a >= 10:
        out = trim(a, 1)
    else:
        out = trim(a, 2)
    return out if out in ("0", "") else sign + out


# ── reading Plotly JSON ──────────────────────────────────────────────────────
def _plain(v: Any) -> Any:
    """A list for a list, and for Plotly's packed arrays ({"dtype": "i4", "bdata": "..."}) the numbers inside."""
    if isinstance(v, dict) and "bdata" in v and v.get("dtype") in _DTYPES:
        import numpy as np
        try:
            a = np.frombuffer(base64.b64decode(v["bdata"]), dtype=np.dtype(_DTYPES[v["dtype"]]))
            shape = v.get("shape")
            if shape and isinstance(shape, (list, str)) and "," not in str(shape):
                a = a.reshape(-1)
            return a.tolist()
        except Exception:
            return v
    return list(v) if isinstance(v, (list, tuple)) else v


def _list(v: Any) -> list | None:
    p = _plain(v)
    return p if isinstance(p, list) else None


def _traces(fig: dict) -> list[dict]:
    return [t for t in fig.get("data") or [] if isinstance(t, dict)]


def _layout(fig: dict) -> dict:
    lay = fig.get("layout")
    if not isinstance(lay, dict):
        lay = fig["layout"] = {}
    return lay


def _axis(lay: dict, name: str) -> dict:
    ax = lay.get(name)
    if not isinstance(ax, dict):
        ax = lay[name] = {}
    return ax


# ── months ───────────────────────────────────────────────────────────────────
def _name_month(word: str) -> int | None:
    w = word.lower().rstrip(".")
    return _FULL.get(w) or _ABBR.get(w)


def _year(y: str) -> int | None:
    n = int(y)
    n = n + 2000 if len(y) == 2 else n
    return n if 1900 <= n <= 2100 else None


def _month_year(v: Any) -> tuple[int, int] | None:
    """(year, month) when the value is a month of a year written in one of the usual ways, else None."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        if float(v).is_integer() and 190001 <= int(v) <= 210012 and 1 <= int(v) % 100 <= 12:
            return int(v) // 100, int(v) % 100
        return None
    if not isinstance(v, str):
        return None
    s = v.strip()
    for pat, fn in (
        (r"^(\d{4})[-/.](\d{1,2})$", lambda m: (int(m[1]), int(m[2]))),
        (r"^(\d{1,2})[-/.](\d{4})$", lambda m: (int(m[2]), int(m[1]))),
        (r"^(\d{4})(\d{2})$", lambda m: (int(m[1]), int(m[2]))),
    ):
        m = re.match(pat, s)
        if m:
            y, mo = fn(m)
            return (y, mo) if 1900 <= y <= 2100 and 1 <= mo <= 12 else None
    m = re.match(r"^([A-Za-z]{3,9})\.?[\s\-,/']*(\d{4}|\d{2})$", s)
    if m and _name_month(m[1]) and _year(m[2]):
        return _year(m[2]), _name_month(m[1])
    m = re.match(r"^(\d{4})[\s\-,/]*([A-Za-z]{3,9})\.?$", s)
    if m and _name_month(m[2]) and _year(m[1]):
        return _year(m[1]), _name_month(m[2])
    return None


def _stamp_months(values: list) -> list[tuple[int, int]] | None:
    """Dates ('2025-07-01T00:00:00') that all stand for a whole month: every one on the 1st, or every one on the last day."""
    parsed = []
    for v in values:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?$", v.strip()) if isinstance(v, str) else None
        if not m:
            return None
        parsed.append((int(m[1]), int(m[2]), int(m[3])))
    import calendar
    if all(d == 1 for _, _, d in parsed) or all(d == calendar.monthrange(y, mo)[1] for y, mo, d in parsed):
        return [(y, mo) for y, mo, _ in parsed]
    return None


def _month_values(values: list) -> list[tuple[int, int]] | None:
    if len(values) < 2 or any(v is None for v in values):
        return None
    got = [_month_year(v) for v in values]
    if all(got):
        return got  # type: ignore[return-value]
    return _stamp_months(values)


def _month_names(values: list) -> list[int] | None:
    got = [_name_month(v) if isinstance(v, str) and re.match(r"^[A-Za-z]{3,9}\.?$", v.strip()) else None for v in values]
    return got if len(values) >= 2 and all(got) else None  # type: ignore[return-value]


_PER_POINT = ("y", "text", "hovertext", "customdata", "textposition", "ids")


def _reorder(trace: dict, order: list[int], n: int) -> None:
    """Puts every per-point array of the trace into `order`."""
    for key in _PER_POINT:
        vals = _list(trace.get(key))
        if vals is not None and len(vals) == n:
            trace[key] = [vals[i] for i in order]
    marker = trace.get("marker")
    if isinstance(marker, dict):
        for key in ("color", "size", "opacity", "line"):
            vals = _list(marker.get(key)) if key != "line" else None
            if vals is not None and len(vals) == n:
                marker[key] = [vals[i] for i in order]


def _fix_months(fig: dict) -> None:
    lay = _layout(fig)
    traces = [t for t in _traces(fig) if t.get("type") in (None, "bar", "scatter", "scattergl", "line") and t.get("orientation") != "h" and "x" in t]
    xs = [_list(t["x"]) for t in traces]
    if not traces or any(x is None for x in xs):
        return
    as_months = [_month_values(x) for x in xs]
    if all(as_months):
        for t, x, ym in zip(traces, xs, as_months):
            n = len(x)
            order = sorted(range(n), key=lambda i: (ym[i], i))
            t["x"] = [f"{ym[i][0]:04d}-{ym[i][1]:02d}-01" for i in order]
            _reorder(t, order, n)
        every = sorted({m for ym in as_months for m in ym})
        first, last = every[0], every[-1]
        n_months = (last[0] - first[0]) * 12 + last[1] - first[1] + 1
        step = next((s for s in (1, 2, 3, 6, 12, 24, 36, 60, 120) if math.ceil(n_months / s) <= MAX_MONTH_TICKS), 120)
        ax = _axis(lay, "xaxis")
        ax.update({"type": "date", "tickformat": "%b %Y", "tickmode": "linear", "dtick": f"M{step}", "tick0": f"{first[0]:04d}-{first[1]:02d}-01"})
        ax.pop("categoryorder", None)
        ax.pop("categoryarray", None)
        return
    as_names = [_month_names(x) for x in xs]
    if all(as_names):
        present = sorted({m for ns in as_names for m in ns})
        for t, x, ns in zip(traces, xs, as_names):
            order = sorted(range(len(x)), key=lambda i: (ns[i], i))
            t["x"] = [x[i] for i in order]
            _reorder(t, order, len(x))
        first_names = {m: next(v for x, ns in zip(xs, as_names) for v, k in zip(x, ns) if k == m) for m in present}
        _axis(lay, "xaxis").update({"type": "category", "categoryorder": "array", "categoryarray": [first_names[m] for m in present]})
        return
    title = _axis_title(_axis(lay, "xaxis"))
    if "month" in title.lower() and all(all(isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 12 for v in x) and len(x) >= 2 for x in xs):
        for t, x in zip(traces, xs):
            n = len(x)
            order = sorted(range(n), key=lambda i: (x[i], i))
            t["x"] = [MONTHS[x[i] - 1][:3] for i in order]
            _reorder(t, order, n)
        _axis(lay, "xaxis").update({"type": "category", "categoryorder": "array", "categoryarray": [m[:3] for m in MONTHS]})


def _axis_title(ax: dict) -> str:
    t = ax.get("title")
    return str(t.get("text") or "") if isinstance(t, dict) else str(t or "")


# ── legend, title ────────────────────────────────────────────────────────────
def _legend_visible(fig: dict) -> bool:
    lay = _layout(fig)
    if lay.get("showlegend") is False:
        return False
    named = [t for t in _traces(fig) if t.get("showlegend") is not False and (t.get("name") or t.get("type") == "pie")]
    return lay.get("showlegend") is True and bool(named) or len(named) > 1 or any(t.get("type") == "pie" for t in named)


def _legend_below(fig: dict) -> None:
    if not _legend_visible(fig):
        return
    lay = _layout(fig)
    old = lay.get("legend") if isinstance(lay.get("legend"), dict) else {}
    title = old.get("title")
    legend = {k: v for k, v in old.items() if k not in ("x", "y", "xanchor", "yanchor", "xref", "yref", "orientation", "traceorder")}
    if isinstance(title, dict):
        legend["title"] = {**title, "side": "left"}
    legend.update({"orientation": "h", "x": 0.5, "xanchor": "center", "xref": "paper", "yref": "container", "y": 0, "yanchor": "bottom"})
    lay["legend"] = legend


def _wrap(text: str, width: int = TITLE_WIDTH, limit: int = TITLE_MAX) -> str:
    if "<br" in text.lower():
        return text
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    lines, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        lines.append(line)
    return "<br>".join(lines)


def _wrap_title(fig: dict) -> None:
    lay = _layout(fig)
    t = lay.get("title")
    text = t.get("text") if isinstance(t, dict) else t
    if not isinstance(text, str) or not text.strip():
        return
    title = dict(t) if isinstance(t, dict) else {}
    wrapped = _wrap(text)
    # One line fits the margin the card already has. Longer titles ask Plotly for more room above the plot (it reserves
    # enough for three lines, which is why titles stop at three).
    title.update({"text": wrapped, "automargin": "<br>" in wrapped, "x": 0, "xanchor": "left", "xref": "paper", "yref": "paper", "y": 1,
                  "yanchor": "bottom", "pad": {"b": 0 if "<br>" in wrapped else 6}})
    title["font"] = {**(title.get("font") if isinstance(title.get("font"), dict) else {}), "size": 15}
    lay["title"] = title


# ── bar labels, ticks ────────────────────────────────────────────────────────
def _labelled(trace: dict) -> bool:
    return bool(trace.get("texttemplate")) or (_list(trace.get("text")) is not None and any(v not in (None, "") for v in _list(trace.get("text")) or [])) \
        or isinstance(trace.get("text"), str) and bool(trace["text"])


def _bar_labels(fig: dict) -> None:
    bars = [t for t in _traces(fig) if t.get("type") == "bar" and _labelled(t)]
    for t in bars:
        horizontal = t.get("orientation") == "h"
        values = _list(t.get("x") if horizontal else t.get("y"))
        if values is None:
            continue
        template = str(t.get("texttemplate") or "")
        given = _list(t.get("text"))
        numeric_text = given is not None and len(given) == len(values) and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in given)
        if not (numeric_text or re.search(r"%\{(?:x|y|value)", template)):
            continue                                   # words as labels: not ours to change
        source = given if numeric_text else values
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in source):
            continue
        if len(values) > MAX_LABELLED_BARS:
            for key in ("text", "texttemplate", "textposition", "textangle"):
                t.pop(key, None)                       # too many to print: the hover has them
            continue
        t["text"] = [short_number(v) for v in source]
        t.pop("texttemplate", None)
        t.update({"textposition": "outside", "textangle": 0, "cliponaxis": False})
        t["textfont"] = {**(t.get("textfont") if isinstance(t.get("textfont"), dict) else {}), "size": 12}


def _surely_category(labels: list[str]) -> bool:
    """Words, not numbers and not anything the browser might read as a date: only then may ticks be thinned by count."""
    return bool(labels) and all(re.search(r"[A-Za-z]", v) and not re.match(r"^\d{1,4}[-/.]\d", v) and _month_year(v) is None for v in labels)


def _ticks(fig: dict) -> None:
    lay = _layout(fig)
    if {t.get("type") for t in _traces(fig)} & {"pie", "sunburst", "treemap", "funnelarea", "indicator"}:
        return
    for name in ("xaxis", "yaxis"):
        _axis(lay, name)["automargin"] = True
    ax = lay["xaxis"]
    if ax.get("type") not in (None, "category") or ax.get("dtick"):
        return
    labels = list({v: 1 for t in _traces(fig) if t.get("orientation") != "h" for v in (_list(t.get("x")) or []) if isinstance(v, str)})
    if len(labels) > MAX_CATEGORY_TICKS and _surely_category(labels):
        ax.update({"type": "category", "tickmode": "linear", "tick0": 0, "dtick": math.ceil(len(labels) / MAX_CATEGORY_TICKS)})


def tidy_layout(fig: dict) -> dict:
    """Lays one chart out for a card. Never raises: each step that fails leaves the figure as that step found it."""
    if not isinstance(fig, dict):
        return fig
    for step in (_fix_months, _bar_labels, _legend_below, _wrap_title, _ticks):
        try:
            step(fig)
        except Exception:
            continue
    return fig


def finish_chart(fig: dict, title: str = "") -> dict:
    """What every drawn chart goes through before it is shown: colours explained or neutral, then laid out."""
    return tidy_layout(explain_or_neutral(fig, title))
