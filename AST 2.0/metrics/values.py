"""
values.py - a metric computed for every period of a table, and for the groups of two periods.

    over_time(table, definition, period, complete_to)     one Value for each finished period, and what must be said about the rows
    rows_where(table, condition)                          which rows meet one filter
    in_groups(table, definition, period, split, wanted)   {period start: {group: (upper number, lower number)}}, and the same without the split

Each calculation is a query plan: DuckDB computes it, pandas computes it again (analysis/plan_verify.py), and when they differ nothing is
returned. For a ratio both parts are verified first and divided afterwards. Nothing below the line gives no value, never 0.

A finished period without any row is 0 for a sum or a count, because somebody has confirmed that the data is complete. For everything
else it has no value.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

import numpy as np
import pandas as pd

from analysis import plan_verify, query_plan
from metrics import periods
from metrics.definition import AVG, COUNT, DISTINCT, SUM, Definition, Part, fits, fits_filter

OK, NONE = "ok", "none"                     # none: there is no value, such as after a division by nothing
BLANK = "(blank)"
_P, _S, _ROWS, _TOP, _BELOW = "p", "s", "n", "a", "b"


class NotVerified(RuntimeError):
    """The two computations differ, or one of them could not run. No value may be shown."""


@dataclass(frozen=True)
class Value:
    start: date
    value: Optional[float]
    rows: int
    status: str = OK


@dataclass(frozen=True)
class OverTime:
    values: list[Value]
    without_date: int                       # rows that are in no period
    open: int = 0                           # rows in periods that are not over yet, or are after the last complete day


def _prepared(table: pd.DataFrame, definition: Definition, period: str, split: Optional[str] = None) -> tuple[pd.DataFrame, dict]:
    """Only the columns that are used, under names of our own, so that no name in a file can be in the way."""
    names = {c: f"c{i}" for i, c in enumerate(dict.fromkeys([*definition.columns, *([split] if split else [])]))}
    work = pd.DataFrame({names[c]: table[c].reset_index(drop=True) for c in names})
    work[_P] = periods.starts(work[names[definition.date]], period)
    if split:
        work[_S] = [group_name(v) for v in work[names[split]].tolist()]
        work[_S] = work[_S].astype("str")
    return work, names


def group_name(value) -> str:
    if value is None or value is pd.NA or value is pd.NaT or value != value:
        return BLANK
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return "yes" if value is True else "no" if value is False else str(value).strip() or BLANK


def _verified(plan: dict, work: pd.DataFrame) -> pd.DataFrame:
    try:
        checked = query_plan.validate_plan({**plan, "limit": query_plan.MAX_LIMIT}, work)
        done = query_plan.execute_plan(checked, work)
    except (query_plan.PlanError, query_plan.PlanExecutionError) as e:
        print(f"[metrics] a calculation could not run: {type(e).__name__}", flush=True)
        raise NotVerified() from None
    verdict = plan_verify.verify(checked, work, done.frame)
    if verdict.status != "verified" or len(done.frame) >= query_plan.MAX_LIMIT:
        print(f"[metrics] a calculation was not verified: {verdict.status}", flush=True)
        raise NotVerified()
    return done.frame


def rows_where(table: pd.DataFrame, condition: tuple) -> np.ndarray:
    """Which rows meet one filter: (column, op, value). Found by pandas and counted by DuckDB. Raises Unusable when it does not fit."""
    column, op, value = condition
    fits_filter(table, condition)
    work = pd.DataFrame({"c": table[column].reset_index(drop=True)})
    one = {"column": "c", "op": op, **({} if value is None else {"value": list(value) if isinstance(value, tuple) else value})}
    plan = {"select": [{"agg": COUNT, "as": _ROWS}], "filters": [one]}
    counted = int(_verified(plan, work)[_ROWS].iloc[0])
    hit = plan_verify._filter_mask(query_plan.validate_plan(plan, work).filters[0], work["c"])
    if int(hit.sum()) != counted:
        raise NotVerified()
    return hit


def _filters(definition: Definition, names: dict) -> list:
    return [{"column": names[c], "op": op, **({} if v is None else {"value": list(v) if isinstance(v, tuple) else v})} for c, op, v in definition.filters]


def _item(part: Part, names: dict, name: str) -> dict:
    return {"agg": part.agg, "column": names[part.column] if part.column else None, "as": name}


def _number(v) -> Optional[float]:
    return None if v is None or v is pd.NA or v != v else float(v)


def over_time(table: pd.DataFrame, definition: Definition, period: str, complete_to: date) -> OverTime:
    fits(definition, table, new=False)
    work, names = _prepared(table, definition, period)
    without = int(work[_P].isna().sum())
    done = _verified({"select": [{"column": _P}, {"agg": COUNT, "as": _ROWS}, _item(definition.calculation, names, _TOP), *([_item(definition.below, names, _BELOW)] if definition.below else [])],
                      "filters": [*_filters(definition, names), {"column": _P, "op": "not_null"}], "group_by": [_P]}, work)
    found = {row[_P].date(): row for row in done.to_dict("records")}
    dated = work[_P].dropna()
    if not len(dated):
        return OverTime([], without)
    zero = definition.below is None and definition.calculation.agg in (SUM, COUNT, DISTINCT)
    first = dated.min().date()              # also when its rows are filtered out: the data begins there
    out = []
    for start in periods.every(first, periods.start_of(complete_to, period), period):
        if not periods.finished(start, period, complete_to):
            break
        row = found.get(start)
        if row is None:
            out.append(Value(start, 0.0 if zero else None, 0, OK if zero else NONE))
            continue
        value = _number(row[_TOP])
        if definition.below:
            under = _number(row[_BELOW])
            value = value / under if value is not None and under else None
        out.append(Value(start, value, int(row[_ROWS]), NONE if value is None else OK))
    counted = {v.start for v in out}
    return OverTime(out, without, sum(int(r[_ROWS]) for s, r in found.items() if s not in counted))


Groups = dict[str, tuple[Optional[float], Optional[float]]]


def in_groups(table: pd.DataFrame, definition: Definition, period: str, split: Optional[str], wanted: list[date]) -> tuple[dict[date, Groups], dict[date, tuple]]:
    """(for each period its groups, for each period the whole). Of an average the two numbers are its sum and how many values it has; without
    a lower part the lower number is None. The whole is a calculation of its own, not a sum of the groups."""
    fits(definition, table, new=False)
    work, names = _prepared(table, definition, period, split)
    top, below = definition.calculation, definition.below
    rate = below is None and top.agg == AVG
    if rate:                                    # the number of values that are filled in: rows where it is blank do not count
        top = Part(SUM, top.column)
    items = [_item(top, names, _TOP), *([_item(below, names, _BELOW)] if below else []), *([{"agg": COUNT, "column": names[top.column], "as": _BELOW}] if rate else [])]
    plan = {"filters": [*_filters(definition, names), {"column": _P, "op": "in", "value": [d.isoformat() for d in wanted]}]}
    pair = lambda row: (_number(row[_TOP]), _number(row[_BELOW]) if below or rate else None)
    whole = {row[_P].date(): pair(row) for row in _verified({**plan, "select": [{"column": _P}, *items], "group_by": [_P]}, work).to_dict("records")}
    parts: dict[date, Groups] = {d: {} for d in wanted}
    if split:
        for row in _verified({**plan, "select": [{"column": _P}, {"column": _S}, *items], "group_by": [_P, _S]}, work).to_dict("records"):
            parts[row[_P].date()][row[_S]] = pair(row)
    empty = (0.0 if definition.adds_up or rate or definition.is_rate else None, 0.0 if below or rate else None)
    return parts, {d: whole.get(d, empty) for d in wanted}
