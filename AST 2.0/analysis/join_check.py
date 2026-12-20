"""
join_check.py - what a join did to the rows, in plain words, worked out by code from the tables themselves.

    build_check(code, frames, result, ...) -> the "Join check" shown under a join result

It holds the rows in each table and in the result; warnings about repeated keys, rows with no match and empty keys; blanks
and distinct values per column; and, for one narrow kind of query, an independent recount.

THE RECOUNT. The word "matched" appears only when a second computation really ran and agreed. That is done for a pure join:
whole tables, joined on equal columns, with nothing grouped, totalled, filtered, limited or calculated. pandas joins the
same tables on the same columns, sharing no code with DuckDB, and the row count and one key total are compared with the
result on screen. Every other query says that it was not cross-checked, and why.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
import pandas as pd

from analysis import sql_reader as sr

MAX_RECOUNT_ROWS = 3_000_000
MAX_WARNINGS = 8
EXACT_INT = 2 ** 53


def _n(count: int, word: str = "row") -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


# ── keys ──────────────────────────────────────────────────────────────────
def _same_kind(a: pd.Series, b: pd.Series) -> Optional[tuple]:
    """Both columns in one comparable type, or None when the database would have to convert one of them."""
    t = pd.api.types
    if t.is_bool_dtype(a) or t.is_bool_dtype(b):
        return (a, b) if t.is_bool_dtype(a) and t.is_bool_dtype(b) else None
    if t.is_numeric_dtype(a) and t.is_numeric_dtype(b):
        if t.is_integer_dtype(a) and t.is_integer_dtype(b):
            return a.astype("Int64"), b.astype("Int64")
        for s in (a, b):
            if t.is_integer_dtype(s) and s.notna().any() and s.abs().max() > EXACT_INT:
                return None
        return a.astype("float64"), b.astype("float64")
    if t.is_datetime64_any_dtype(a) and t.is_datetime64_any_dtype(b):
        return (a, b) if getattr(a.dt, "tz", None) is None and getattr(b.dt, "tz", None) is None else None

    def text(s):
        return t.is_string_dtype(s) if not t.is_object_dtype(s) else all(isinstance(v, str) for v in s.dropna())
    return (a.astype(object), b.astype(object)) if text(a) and text(b) else None


def _codes(left: list, right: list) -> Optional[tuple]:
    """One number per key on each side, the same number for equal keys; -1 for an empty key, which never matches."""
    cols = {}
    for i, (a, b) in enumerate(zip(left, right)):
        pair = _same_kind(a, b)
        if pair is None:
            return None
        cols[i] = pd.concat([s.reset_index(drop=True) for s in pair], ignore_index=True)
    both = pd.DataFrame(cols)
    codes = both.groupby(list(cols), sort=False, dropna=True).ngroup()
    codes = codes.where(both.notna().all(axis=1), -1).fillna(-1).astype("int64").to_numpy()
    return codes[:len(left[0])], codes[len(left[0]):]


class _Match:
    """How the keys on the two sides of one join line up."""

    def __init__(self, left: np.ndarray, right: np.ndarray):
        size = int(max(left.max(initial=-1), right.max(initial=-1))) + 1
        self.empty = int((left < 0).sum()), int((right < 0).sum())
        lc = np.bincount(left[left >= 0], minlength=size)
        rc = np.bincount(right[right >= 0], minlength=size)
        both = (lc > 0) & (rc > 0)
        self.pairs = int((lc.astype(object) * rc).sum()) if size else 0
        self.unmatched = int(lc[~both].sum()), int(rc[~both].sum())
        self.repeats = bool((lc[both] > 1).any()), bool((rc[both] > 1).any())


# ── warnings ──────────────────────────────────────────────────────────────
def _join_warnings(sel: sr.Select, frames: dict, large: set, warnings: list, notes: list) -> None:
    names = [r.table or r.alias for r in sel.relations]
    label = [r.table if [x.table for x in sel.relations].count(r.table) == 1 else r.alias for r in sel.relations]
    repeated: dict = {}                       # table position -> the key whose repeats multiply that table's rows
    for join in sel.joins:
        right = join.right
        lefts = {pair[0][0] for pair in join.on or []}
        tables = {sel.relations[i].table for i in lefts | {right}}
        if not join.on or len(lefts) != 1 or None in tables:
            notes.append(f"The match with {names[right] or 'a nested query'} was not checked: it uses more than equal "
                         "columns of two uploaded tables.")
            continue
        if tables & large:
            notes.append(f"The match between {label[next(iter(lefts))]} and {label[right]} was not checked: one of them is a very large file.")
            continue
        left = lefts.pop()
        lf, rf = frames[sel.relations[left].table], frames[sel.relations[right].table]
        lcols, rcols = [p[0][1] for p in join.on], [p[1][1] for p in join.on]
        codes = _codes([lf[c] for c in lcols], [rf[c] for c in rcols])
        a, b = label[left], label[right]
        akey, bkey = f"{a}.{' + '.join(map(str, lcols))}", f"{b}.{' + '.join(map(str, rcols))}"
        if codes is None:
            notes.append(f"The match between {akey} and {bkey} was not checked: they hold different kinds of values.")
            continue
        m = _Match(*codes)
        if m.repeats[0] and m.repeats[1]:
            warnings.append(f"{akey} and {bkey} both have repeated values, so this join multiplies rows: "
                            f"{_n(len(lf))} and {_n(len(rf))} give {_n(m.pairs, 'matching pair')}.")
        elif m.repeats[1] and m.pairs > len(lf):
            warnings.append(f"Rows grew from {len(lf):,} to {m.pairs:,}: {bkey} has repeated values, so each row of {a} repeats.")
        if m.repeats[1]:
            repeated.update({i: bkey for i in range(right)})
        if m.repeats[0] or left in repeated:
            repeated.setdefault(right, akey if m.repeats[0] else repeated.get(left))
        if m.pairs == 0:
            warnings.append(f"No value of {akey} matches any value of {bkey}.")
        sides = [(a, b, lcols, m.empty[0], m.unmatched[0], join.kind in ("LEFT", "FULL"), len(lf)),
                 (b, a, rcols, m.empty[1], m.unmatched[1], join.kind in ("RIGHT", "FULL"), len(rf))]
        for mine, other, cols, empty, unmatched, kept, _ in sides:
            if unmatched and m.pairs:
                they = "it is" if unmatched == 1 else "they are"
                fate = f"{they} kept, with the {other} columns blank" if kept else f"{they} left out"
                warnings.append(f"{_n(unmatched)} in {mine} {'has' if unmatched == 1 else 'have'} no match in {other}, so {fate}.")
            if empty:
                warnings.append(f"{_n(empty)} in {mine} {'has' if empty == 1 else 'have'} an empty "
                                f"{' or '.join(map(str, cols))}, so {'it matches' if empty == 1 else 'they match'} nothing.")
    _double_counting(sel, label, repeated, warnings)


def _double_counting(sel: sr.Select, label: list, repeated: dict, warnings: list) -> None:
    """SUM of a column whose table's rows were repeated by the join adds the same value more than once."""
    for item in sel.items():
        for e in sr.children(item):
            if e.get("class") != "FUNCTION" or e.get("function_name") not in ("sum", "avg") or e.get("distinct"):
                continue
            refs = [sel.resolve(c) for c in sr.children(e.get("children")) if c.get("class") == "COLUMN_REF"]
            if refs and all(refs) and all(i in repeated for i, _ in refs):
                i, col = refs[0]
                verb = "added up" if e["function_name"] == "sum" else "averaged"
                warnings.append(f"{label[i]}.{col} is {verb} after the join, where rows of {label[i]} repeat because "
                                f"{repeated[i]} has repeated values. The same value is counted more than once.")


# ── the recount ───────────────────────────────────────────────────────────
def _why_not_covered(query: Optional[sr.Query], sel: Optional[sr.Select], large: set) -> Optional[str]:
    if query is None:
        return "the query could not be read"
    node, mods = query.node, query.modifiers
    if node.get("type") != "SELECT_NODE":
        return "it combines several queries"
    if any(n.get("class") == "SUBQUERY" or n.get("type") == "SUBQUERY" for n in sr.walk(node)) \
            or (node.get("cte_map") or {}).get("map"):
        return "it is built in several steps"
    if node.get("group_expressions") or node.get("having") or any(sr.is_aggregate(e) for i in sel.items() for e in sr.children(i)):
        return "it groups or totals rows"
    if node.get("where_clause") or node.get("qualify"):
        return "it filters rows"
    if "LIMIT_MODIFIER" in mods or "LIMIT_PERCENT_MODIFIER" in mods or node.get("sample"):
        return "it keeps only part of the rows"
    if "DISTINCT_MODIFIER" in mods:
        return "it removes repeated rows"
    if not sel.joins:
        return "it does not join tables"
    if any(i.get("class") not in ("COLUMN_REF", "STAR") or i.get("expr") or i.get("replace_list") for i in sel.items()):
        return "it calculates new columns"
    if not sel.readable or any(r.table is None for r in sel.relations) or any(not j.on for j in sel.joins):
        return "the tables are linked by more than equal columns"
    if {r.table for r in sel.relations} & large:
        return "one of the tables is a very large file"
    return None


def _shown_at(sel: sr.Select, frames: dict, key: tuple, width: int) -> Optional[int]:
    """Where a key column sits in the result, worked out from the select list by position, never by name."""
    spots, at = [], 0
    for item in sel.items():
        if item.get("class") == "COLUMN_REF":
            if sel.resolve(item) == key:
                spots.append(at)
            at += 1
            continue
        if item.get("exclude_list") or item.get("qualified_exclude_list") or item.get("rename_list") or item.get("columns") \
                or any(j.using for j in sel.joins):
            return None
        for i, rel in enumerate(sel.relations):
            if item.get("relation_name") and item["relation_name"].lower() != rel.alias.lower():
                continue
            for c in frames[rel.table].columns:
                if (i, c) == key:
                    spots.append(at)
                at += 1
    return spots[0] if spots and at == width else None


def _key_total(s: pd.Series):
    """A figure that changes if the wrong rows were joined: the sum of a number key, else how many keys are filled."""
    if pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s):
        return float(s.astype("float64").sum())
    return float(s.notna().sum())


def recount(query: Optional[sr.Query], sel: Optional[sr.Select], frames: dict, large: set, result: pd.DataFrame) -> dict:
    why = _why_not_covered(query, sel, large)
    if why:
        return {"status": "not_covered", "text": f"Not cross-checked: only plain joins are recounted, and for this query {why}."}

    def skip(reason):
        return {"status": "not_covered", "text": f"Not cross-checked: {reason}."}
    needed = {pair[side] for j in sel.joins for pair in j.on for side in (0, 1)}

    def name_of(key):
        return f"{key[0]}:{key[1]}"

    def part(i):
        f = frames[sel.relations[i].table]
        return pd.DataFrame({name_of((k, c)): f[c].reset_index(drop=True) for (k, c) in sorted(needed, key=str) if k == i})
    acc = part(0)
    for join in sel.joins:
        right = part(join.right)
        codes = _codes([acc[name_of(p[0])] for p in join.on], [right[name_of(p[1])] for p in join.on])
        if codes is None:
            return skip("the matching columns hold different kinds of values")
        lk, rk = codes
        if _Match(lk, rk).pairs + len(acc) + len(right) > MAX_RECOUNT_ROWS:
            return skip("the result is too large to recount here")
        # Empty keys get a number of their own on each side, so pandas, like SQL, never matches them.
        lk = np.where(lk < 0, -2 - np.arange(len(lk)), lk)
        rk = np.where(rk < 0, -2 - len(lk) - np.arange(len(rk)), rk)
        acc = acc.assign(_k=lk).merge(right.assign(_k=rk), on="_k",
                                      how="outer" if join.kind == "FULL" else join.kind.lower()).drop(columns="_k")
    if len(acc) != len(result):
        return {"status": "mismatch", "text": f"Row count did NOT match an independent recount: the query returned "
                                              f"{_n(len(result))}, the recount gives {len(acc):,}. Check this result before using it."}
    text = "Row count matched an independent recount"
    for key in (k for j in sel.joins for p in j.on for k in p):
        at = _shown_at(sel, frames, key, result.shape[1])
        if at is None:
            continue
        shown, counted = result.iloc[:, at], acc[name_of(key)]
        numeric = pd.api.types.is_numeric_dtype(frames[sel.relations[key[0]].table][key[1]])
        name = f"{sel.relations[key[0]].alias}.{key[1]}"
        what = f"total of {name}" if numeric else f"number of filled {name} values"
        if not math.isclose(_key_total(shown), _key_total(counted), rel_tol=1e-9, abs_tol=1e-6):
            return {"status": "mismatch", "text": f"The {what} did NOT match an independent recount, although the row count did. "
                                                  "Check this result before using it."}
        return {"status": "matched", "text": f"{text}, and so did the {what}."}
    return {"status": "matched", "text": text + "."}


# ── rows shown ────────────────────────────────────────────────────────────
def limit_of(query: Optional[sr.Query]) -> Optional[tuple]:
    """(limit, offset) of the outermost query when both are plain numbers."""
    m = query.modifiers.get("LIMIT_MODIFIER") if query else None
    if not m:
        return None
    value = [0 if not m.get(k) else sr.constant(m[k]) for k in ("limit", "offset")]
    return tuple(value) if all(type(v) is int for v in value) and m.get("limit") else None


def needs_total(query: Optional[sr.Query], rows: int) -> bool:
    """Did LIMIT cut the result, so that the real total is still unknown?"""
    cut = limit_of(query)
    return bool(cut and rows and rows >= cut[0] and not cut[1])


def may_be_cut(query: Optional[sr.Query], rows: int) -> bool:
    """Could rows be missing from the result because of a LIMIT or an OFFSET?"""
    if query is None or "LIMIT_PERCENT_MODIFIER" in query.modifiers:
        return True
    if "LIMIT_MODIFIER" not in query.modifiers:
        return False
    cut = limit_of(query)
    return cut is None or bool(cut[1]) or rows >= cut[0]


def _showing(query, rows: int, shown: int, total: Optional[int]) -> Optional[str]:
    cut = limit_of(query)
    if cut and cut[1]:
        return f"Showing {_n(rows)} from further down the result: the query skips the first {cut[1]:,}."
    if needs_total(query, rows):
        order = "" if "ORDER_MODIFIER" in query.modifiers else ", in no particular order"
        if total == rows:
            return None
        if total is not None:
            return f"Showing the first {shown:,} of {_n(total)}{order}."
        return f"Showing the first {_n(shown)}{order}. The query stops there, so there may be more."
    return f"Showing the first {shown:,} of {_n(rows)}." if shown < rows else None


def column_profile(df: pd.DataFrame) -> list:
    out = []
    for i, name in enumerate(df.columns):
        col = df.iloc[:, i]
        try:
            distinct = int(col.nunique())
        except TypeError:                       # lists and other values that cannot be compared directly
            distinct = int(col.dropna().astype(str).nunique())
        out.append({"column": str(name), "empty": int(col.isna().sum()), "distinct": distinct})
    return out


def build_check(query: Optional[sr.Query], frames: dict, large: set, result: pd.DataFrame, shown: int,
                total: Optional[int] = None) -> dict:
    """`frames`: table name -> the whole table (for a name in `large`, only a sample). `total`: rows without the LIMIT."""
    warnings, notes = [], []
    found = sr.selects(query, {t: list(f.columns) for t, f in frames.items()}) if query else []
    for sel in found:
        _join_warnings(sel, frames, large, warnings, notes)
    outer = found[0] if found and found[0].node is query.node else None
    unique = list(dict.fromkeys(warnings))
    return {
        "tables": [{"table": t, "rows": None if t in large else int(len(f))} for t, f in frames.items()],
        "resultRows": int(len(result)),
        "showing": _showing(query, len(result), shown, total),
        "warnings": unique[:MAX_WARNINGS],
        "notes": list(dict.fromkeys(notes)),
        "columns": column_profile(result),
        "recount": recount(query, outer, frames, large, result),
    }
