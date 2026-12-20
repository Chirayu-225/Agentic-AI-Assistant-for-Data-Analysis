"""
join_present.py - a join result made easier to read, by fixed rules and without a model.

    summarise(query, sel)            the query in plain English, or None when any part of it is not recognised
    pick_chart(df)                   one category and one number: a bar chart; one date and one number: a line chart
    takeaway(df, chart, ...)         one sentence about the result, every figure computed here

Nothing is guessed: a query with one unfamiliar expression has no summary at all, and a share of the total is stated only
when the number really adds up (a sum or a count) and every group is in the result.
"""
from __future__ import annotations

import re
from typing import Optional

import pandas as pd

from analysis import sql_reader as sr

MIN_POINTS, MAX_BARS, MAX_LINE_POINTS = 2, 30, 5000
_KEY_NAME = re.compile(r"(^|_)(id|code|key|sku|no|num|number|ref|reference|uuid|guid|zip|postcode|phone)$", re.I)
_DATE_TEXT = re.compile(r"^\d{4}-\d{2}(-\d{2})?$")


# ── the query in words ────────────────────────────────────────────────────
class _Unreadable(Exception):
    """Something in the query this module has no certain words for."""


def _value(expr: dict) -> str:
    v = sr.constant(expr)
    if v is sr.NOT_CONSTANT or v is None:
        raise _Unreadable
    if isinstance(v, bool):
        return "true" if v else "false"
    return f'"{v}"' if isinstance(v, str) else f"{v:,}"


def _is_date(expr: dict) -> bool:
    return expr.get("class") == "CAST" and sr.constant(expr) is not sr.NOT_CONSTANT


_AGGREGATE_WORDS = {"sum": "the total of {}", "avg": "the average {}", "mean": "the average {}", "min": "the smallest {}",
                    "max": "the largest {}", "median": "the median {}"}
_ARITHMETIC = {"+": "plus", "-": "minus", "*": "times", "/": "divided by"}
_COMPARE = {"COMPARE_EQUAL": ("is", "is"), "COMPARE_NOTEQUAL": ("is not", "is not"),
            "COMPARE_GREATERTHAN": ("is more than", "is after"), "COMPARE_LESSTHAN": ("is less than", "is before"),
            "COMPARE_GREATERTHANOREQUALTO": ("is at least", "is on or after"),
            "COMPARE_LESSTHANOREQUALTO": ("is at most", "is on or before")}


class _Words:
    def __init__(self, sel: sr.Select):
        self.sel = sel
        self.aliases = {str(i["alias"]).lower(): i["alias"] for i in sel.items() if i.get("alias")}
        names = [str(c).lower() for r in sel.relations for c in sel.columns[r.table]]
        self.shared = {n for n in names if names.count(n) > 1}

    def table(self, i: int) -> str:
        r = self.sel.relations[i]
        twice = [x.table for x in self.sel.relations].count(r.table) > 1
        return f"{r.table} ({r.alias})" if twice else r.table

    def column(self, hit: tuple) -> str:
        i, name = hit
        return f"{self.table(i)}.{name}" if str(name).lower() in self.shared else str(name)

    def expr(self, e: dict, alias_first: bool = False) -> str:
        kind = e.get("class")
        if kind == "COLUMN_REF":
            names = e.get("column_names") or []
            if alias_first and len(names) == 1 and names[0].lower() in self.aliases:
                return self.aliases[names[0].lower()]
            hit = self.sel.resolve(e)
            if not hit:
                raise _Unreadable
            return self.column(hit)
        if kind == "CONSTANT":
            return _value(e)
        if kind != "FUNCTION" or e.get("filter") or (e.get("order_bys") or {}).get("orders"):
            raise _Unreadable
        name, args = e.get("function_name"), e.get("children") or []
        if name == "count_star":
            return "the number of rows"
        if name == "count" and len(args) == 1:
            return f"the number of {'different' if e.get('distinct') else 'filled'} {self.expr(args[0])} values"
        if name in _AGGREGATE_WORDS and len(args) == 1 and not e.get("distinct"):
            return _AGGREGATE_WORDS[name].format(self.expr(args[0]))
        if name in _ARITHMETIC and len(args) == 2:
            return f" {_ARITHMETIC[name]} ".join(self._part(a) for a in args)
        if name == "round" and 1 <= len(args) <= 2:
            places = sr.constant(args[1]) if len(args) == 2 else 0
            if type(places) is not int:
                raise _Unreadable
            return f"{self.expr(args[0])} (rounded{f' to {places} decimals' if places else ''})"
        if name in ("year", "month") and len(args) == 1:
            return f"the {name} of {self.expr(args[0])}"
        if name == "date_trunc" and len(args) == 2 and sr.constant(args[0]) in ("year", "quarter", "month", "week", "day"):
            return f"the {sr.constant(args[0])} of {self.expr(args[1])}"
        raise _Unreadable

    def _part(self, e: dict) -> str:
        words = self.expr(e)
        return f"({words})" if e.get("function_name") in _ARITHMETIC else words

    def condition(self, e: dict, inside: bool = False) -> str:
        kind, args = e.get("type"), e.get("children") or []
        if kind in ("CONJUNCTION_AND", "CONJUNCTION_OR"):
            text = (" and " if kind == "CONJUNCTION_AND" else " or ").join(self.condition(c, True) for c in args)
            return f"({text})" if inside else text
        if kind in _COMPARE:
            if e["left"].get("class") == "CONSTANT" or _is_date(e["left"]):
                raise _Unreadable
            date = _is_date(e["right"])
            right = sr.constant(e["right"]) if date else self.expr(e["right"], True)
            return f"{self.expr(e['left'], True)} {_COMPARE[kind][date]} {right}"
        if kind == "COMPARE_BETWEEN":
            low, high = (sr.constant(e[k]) if _is_date(e[k]) else _value(e[k]) for k in ("lower", "upper"))
            return f"{self.expr(e['input'])} is between {low} and {high}"
        if kind in ("COMPARE_IN", "COMPARE_NOT_IN") and len(args) > 1:
            return f"{self.expr(args[0])} is {'one' if kind == 'COMPARE_IN' else 'none'} of {', '.join(_value(a) for a in args[1:])}"
        if kind in ("OPERATOR_IS_NULL", "OPERATOR_IS_NOT_NULL") and len(args) == 1:
            return f"{self.expr(args[0])} is {'empty' if kind == 'OPERATOR_IS_NULL' else 'filled in'}"
        if e.get("function_name") in ("~~", "~~*", "!~~", "!~~*") and len(args) == 2:
            return self._like(e["function_name"], args)
        raise _Unreadable

    def _like(self, op: str, args: list) -> str:
        pattern = sr.constant(args[1])
        m = re.fullmatch(r"(%?)([^%_\\]+)(%?)", pattern) if isinstance(pattern, str) else None
        if not m:
            raise _Unreadable
        verb = {(True, True): "contain", (False, True): "start with", (True, False): "end with",
                (False, False): "equal"}[(bool(m[1]), bool(m[3]))]
        verb = f"does not {verb}" if op.startswith("!") else verb.replace(verb.split()[0], verb.split()[0] + "s", 1)
        return f'{self.expr(args[0])} {verb} "{m[2]}"' + (" in any capitalisation" if op.endswith("*") else "")

    def item(self, i: dict) -> str:
        if i.get("class") == "STAR":
            if any(i.get(k) for k in ("exclude_list", "replace_list", "rename_list", "qualified_exclude_list", "expr", "columns")):
                raise _Unreadable
            rel = str(i.get("relation_name") or "").lower()
            return "all columns" + (f" of {rel and next(r.table for r in self.sel.relations if r.alias.lower() == rel)}" if rel else "")
        words, alias = self.expr(i), i.get("alias")
        plain = i.get("class") == "COLUMN_REF" and alias and alias.lower() == str(i["column_names"][-1]).lower()
        return words if not alias or plain else f"{words} (shown as {alias})"


def _list(parts: list) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def summarise(query: Optional[sr.Query], sel: Optional[sr.Select]) -> Optional[str]:
    if query is None or sel is None or sel.node is not query.node:
        return None
    node, mods = query.node, query.modifiers
    if (node.get("cte_map") or {}).get("map") or node.get("qualify") or node.get("sample") or not sel.readable \
            or any(n.get("class") in ("SUBQUERY", "WINDOW") for n in sr.walk(node)) \
            or any(r.table is None for r in sel.relations) or any(not j.on for j in sel.joins) \
            or len(node.get("group_sets") or []) > 1 or set(mods) - {"ORDER_MODIFIER", "LIMIT_MODIFIER", "DISTINCT_MODIFIER"}:
        return None
    try:
        w = _Words(sel)
        out = [f"Uses {_list([w.table(i) for i in range(len(sel.relations))])}."]
        for j in sel.joins:
            on = " and ".join(f"{w.table(a[0])}.{a[1]} equals {w.table(b[0])}.{b[1]}" for a, b in j.on)
            before = _list([w.table(i) for i in range(j.right)])
            keep = {"INNER": "keeping only rows that match on both sides", "LEFT": f"keeping every row of {before}",
                    "RIGHT": f"keeping every row of {w.table(j.right)}",
                    "FULL": f"keeping every row of {before} and {w.table(j.right)}"}[j.kind]
            out.append(f"Joins {w.table(j.right)} where {on}, {keep}.")
        if node.get("where_clause"):
            out.append(f"Keeps only rows where {w.condition(node['where_clause'])}.")
        shown = _list([w.item(i) for i in sel.items()])
        groups = [_grouped(w, sel, g) for g in node.get("group_expressions") or []]
        out.append(f"Groups the rows by {_list(groups)} and shows {shown}." if groups else f"Shows {shown}.")
        if node.get("having"):
            out.append(f"Keeps only groups where {w.condition(node['having'])}.")
        if "DISTINCT_MODIFIER" in mods:
            if mods["DISTINCT_MODIFIER"].get("distinct_on_targets"):
                return None
            out.append("Shows repeated rows once.")
        if "ORDER_MODIFIER" in mods:
            keys = []
            for o in mods["ORDER_MODIFIER"]["orders"]:
                direction = "highest first" if o["type"] == "DESCENDING" else "lowest first"
                keys.append(f"{_grouped(w, sel, o['expression'])} ({direction})")
            out.append(f"Sorts by {_list(keys)}.")
        if "LIMIT_MODIFIER" in mods:
            m = mods["LIMIT_MODIFIER"]
            n = sr.constant(m.get("limit") or {})
            if type(n) is not int or m.get("offset"):
                return None
            out.append(f"Stops after {n:,} row{'' if n == 1 else 's'}.")
        return " ".join(out)
    except (_Unreadable, KeyError, IndexError, TypeError, StopIteration):
        return None


def _grouped(w: _Words, sel: sr.Select, e: dict) -> str:
    """A GROUP BY or ORDER BY entry, which may be the position of a shown column: GROUP BY 1."""
    n = sr.constant(e)
    if type(n) is int:
        item = sel.items()[n - 1] if n >= 1 else None
        if item is None or item.get("class") == "STAR" or any(i.get("class") == "STAR" for i in sel.items()[:n]):
            raise _Unreadable
        return item["alias"] if item.get("alias") else w.expr(item)
    return w.expr(e, alias_first=True)


# ── the chart rule ────────────────────────────────────────────────────────
def _kind(name: str, col: pd.Series) -> str:
    t = pd.api.types
    present = col.dropna()
    if t.is_datetime64_any_dtype(col):
        return "date"
    if t.is_bool_dtype(col):
        return "category"
    if t.is_numeric_dtype(col):
        if name.lower() == "year" and len(present) and ((present >= 1900) & (present <= 2100)).all():
            return "date"
        return "key" if _KEY_NAME.search(name) else "number"
    if len(present) and all(isinstance(v, str) for v in present):
        return "date" if all(_DATE_TEXT.match(v) for v in present) else "key" if _KEY_NAME.search(name) else "category"
    if len(present) and all(hasattr(v, "isoformat") for v in present):
        return "date"
    return "other"


def _words(name: str) -> str:
    return " ".join(str(name).replace("_", " ").split())


def _label(v) -> str:
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return "(empty)"
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d") if not (getattr(v, "hour", 0) or getattr(v, "minute", 0)) else v.strftime("%Y-%m-%d %H:%M")
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def pick_chart(df: pd.DataFrame) -> Optional[dict]:
    """{"type", "x", "y", "xName", "yName", "title"}, or None when the rule does not apply."""
    if df.columns.duplicated().any() or len(df) < MIN_POINTS:
        return None
    kinds: dict = {}
    for name in df.columns:
        kinds.setdefault(_kind(str(name), df[name]), []).append(name)
    numbers, dates = kinds.get("number", []), kinds.get("date", [])
    groups = kinds.get("category", []) or ([] if dates else kinds.get("key", []))     # a key is a label only when nothing better is
    if len(numbers) != 1 or kinds.get("other") or len(dates) + len(groups) != 1:
        return None
    x, y = (dates or groups)[0], numbers[0]
    part = df[[x, y]].dropna(subset=[y] + ([x] if dates else []))
    if len(part) < MIN_POINTS or part[x].duplicated().any() or len(part) > (MAX_LINE_POINTS if dates else MAX_BARS):
        return None
    if dates:
        part = part.sort_values(x, kind="stable")
    return {"type": "line" if dates else "bar", "x": [_label(v) for v in part[x]], "y": [float(v) for v in part[y]],
            "xName": str(x), "yName": str(y), "title": f"{_words(y)} by {_words(x)}"}


# ── the one-line takeaway ─────────────────────────────────────────────────
def adds_up(sel: Optional[sr.Select], df: pd.DataFrame, column: str) -> bool:
    """Is this column a plain sum or count per group, with no group left out? Only then is a share of the total true."""
    if sel is None or sel.node.get("having") or sel.node.get("qualify") or not sel.node.get("group_expressions") \
            or len(sel.node.get("group_sets") or []) > 1:
        return False
    items = sel.items()
    if len(items) != df.shape[1] or any(i.get("class") == "STAR" for i in items):
        return False
    e = items[list(df.columns).index(column)]
    if e.get("function_name") == "round" and e.get("children"):
        e = e["children"][0]
    return e.get("function_name") in ("sum", "count", "count_star") and not e.get("distinct") and not e.get("filter")


def _plural(name: str) -> str:
    s = _words(name)
    if re.search(r"[^s]s$", s) and not re.search(r"(us|is)$", s):
        return s                                # already plural
    if re.search(r"[^aeiou]y$", s):
        return s[:-1] + "ies"
    return s + ("es" if re.search(r"(s|x|z|ch|sh)$", s) else "s")


def _figure(v: float) -> str:
    return f"{int(v):,}" if float(v).is_integer() else f"{v:,.2f}"


def _percent(share: float) -> str:
    if 0 < share < 0.01:
        return "less than 1%"
    if 0.995 <= share < 1:
        return "more than 99%"
    return f"{share * 100:.0f}%"


def takeaway(df: pd.DataFrame, chart: Optional[dict], additive: bool, complete: bool) -> Optional[str]:
    """`additive`: see adds_up. `complete`: no LIMIT cut the result."""
    if not chart:
        return None
    y, values, labels = _words(chart["yName"]), chart["y"], chart["x"]
    scope = "" if complete else "Among the rows shown, "

    def sentence(text):
        return scope + text if scope else text[:1].upper() + text[1:]
    if chart["type"] == "line":
        first, last = values[0], values[-1]
        moved = "" if first <= 0 or first == last else f", {'up' if last > first else 'down'} {_percent(abs(last - first) / first)}"
        return sentence(f"{y} went from {_figure(first)} ({labels[0]}) to {_figure(last)} ({labels[-1]}){moved}.")
    ranked = sorted(zip(values, labels), key=lambda p: -p[0])
    total = sum(values)
    if additive and complete and min(values) >= 0 and total > 0:
        if len(ranked) >= 5:
            return f"Top 3 {_plural(chart['xName'])} make up {_percent(sum(v for v, _ in ranked[:3]) / total)} of the total {y}."
        if ranked[0][0] > ranked[1][0]:
            return f"{ranked[0][1]} makes up {_percent(ranked[0][0] / total)} of the total {y}."
    top = [label for v, label in ranked if v == ranked[0][0]]
    if len(top) == len(ranked):
        return sentence(f"every {_words(chart['xName'])} has the same {y}: {_figure(ranked[0][0])}.")
    if len(top) > 1:
        return sentence(f"the highest {y} is {_figure(ranked[0][0])}, shared by {len(top)} {_plural(chart['xName'])}.")
    return sentence(f"{ranked[0][1]} has the highest {y} ({_figure(ranked[0][0])}) and {ranked[-1][1]} the lowest ({_figure(ranked[-1][0])})."
                    if ranked[-1][0] < ranked[-2][0] or len(ranked) == 2 else
                    f"{ranked[0][1]} has the highest {y}: {_figure(ranked[0][0])}.")
