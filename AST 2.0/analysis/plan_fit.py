"""
plan_fit.py - does a plan fit the question and the data? The double calculation (plan_verify.py) proves that the plan was computed
correctly. It cannot see that the plan asks for something that is not there. What can be found without a model is found here.

    doubt(question, plan, df)              why the answer may not be called cross-checked, or None: a text that no row has, or a value that the
                                           question names and the calculation does not use
    unknown_value(plan, df)                the first such text, as (filter, value, how it is written in the data or "")
    remarks(plan, df, frame, question)     what has to be said beside a right answer: only the first rows are shown, others have the same value
                                           as the last one, blanks were left out, a group has no name. With the true number of rows

The sentences hold values from the file. They are for the page. An AI program outside of the app gets others (outside/summaries.py).
"""
from __future__ import annotations

import re
from dataclasses import replace
from typing import NamedTuple, Optional

import numpy as np
import pandas as pd

from analysis import plan_verify, query_plan as qp

MOST_VALUES = 50                # a column with more is not looked through for words of the question
# Words of a question that are also values of some column ("Yes", "New", "Other"), and say nothing about it.
_COMMON = frozenset("""a all and any are at average be bottom by count day days do does each every first for from had has have high how i in is it last least less list low many max
maximum me mean median min minimum month more most n na name new no none not number of off on one or other out over per rate row rows show single some sum than that the there
this to top total under unknown up us value was were what when where which who with year yes""".split())
_NUMBERS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")


def _plain(text) -> str:
    return " ".join(str(text).split()).casefold()


def _texts(value) -> tuple:
    return tuple(v for v in (value if isinstance(value, tuple) else (value,)) if isinstance(v, str))


def unknown_value(plan: qp.Plan, df: pd.DataFrame) -> Optional[tuple]:
    for f in plan.filters:
        if f.op not in ("=", "!=", "in", "not_in", "contains") or not _texts(f.value):
            continue
        there = set(map(str, df[f.column].dropna().unique()))
        for v in _texts(f.value):
            if f.op == "contains":
                if not any(v.lower() in t.lower() for t in there):
                    return f, v, ""
            elif v not in there:
                return f, v, next((t for t in sorted(there) if _plain(t) == _plain(v)), "")
    return None


def _named_in(question: str, value: str) -> bool:
    if len(value) <= 3:                                     # IN, OR and US are words too, in small letters
        return bool(re.search(rf"(?<!\w){re.escape(value)}(?!\w)", question))
    return bool(re.search(rf"(?<!\w){re.escape(_plain(value))}(?!\w)", _plain(question)))


def unused_value(question: str, plan: qp.Plan, df: pd.DataFrame) -> Optional[tuple]:
    """(column, value) that the question names, when the calculation neither chooses by it nor shows the column."""
    in_names = {w for c in df.columns for w in re.findall(r"[^\W_]+", str(c).casefold())}
    shown = {i.column for i in plan.select if i.agg is None} | set(plan.group_by)
    chosen = [(f, _plain(v)) for f in plan.filters for v in _texts(f.value)]
    for column in df.columns:
        if column in shown or qp._kind(df[column]) != "str":
            continue
        values = df[column].dropna().unique()
        if len(values) > MOST_VALUES:
            continue
        for v in map(str, values):
            words = re.findall(r"[^\W_]+", v.casefold())
            code = len(v) <= 3 and v.isupper()
            if not words or all((w in _COMMON and not code) or w in in_names or w.isdigit() for w in words) or not _named_in(question, v):
                continue
            if not any(_plain(v) == c or (f.op == "contains" and c in _plain(v)) or _plain(v) in c for f, c in chosen):
                return column, v
    return None


def doubt(question: str, plan: qp.Plan, df: pd.DataFrame) -> Optional[str]:
    if found := unknown_value(plan, df):
        f, value, written = found
        has = f"no text in {f.column} contains “{value}”" if f.op == "contains" else f"no row has “{value}” in {f.column}"
        return f"{has}, but there is “{written}”" if written else f"{has}. Check the spelling"
    if found := unused_value(question, plan, df):
        column, value = found
        return f"the question names “{value}”, a value of {column}, but the calculation does not use it"
    return None


class Remarks(NamedTuple):
    said: list                  # sentences
    total: Optional[int]        # how many rows there are, when only the first are in the frame and that has to be said
    is_cut: bool                # ... also when their number could not be found


def _asked_for(number: int, question: str) -> bool:
    words = set(re.findall(r"\w+", question.casefold().replace(",", "")))
    return str(number) in words or (number <= len(_NUMBERS) and _NUMBERS[number - 1] in words)


def cut(plan: qp.Plan, df: pd.DataFrame, frame: pd.DataFrame) -> Optional[tuple]:
    """(how many rows there are without the limit or None, how many of the others equal the last one shown). None: nothing is cut off.
    The number is given when both computations agree on it."""
    if len(frame) < plan.limit:
        return None
    whole = plan_verify.reference_execute(replace(plan, limit=max(len(df), 1)), df)
    counted = qp.count_rows(plan, df)
    if counted <= len(frame) and len(whole) <= len(frame):
        return None
    equal = 0
    if plan.order_by and len(whole) > len(frame) > 0:
        columns = [b for b, _ in plan.order_by]
        last = plan_verify._rows(frame[columns].tail(1))[0]
        for row in plan_verify._rows(whole[columns].iloc[len(frame):]):
            if not all(plan_verify._close(x, y) for x, y in zip(row, last)):
                break
            equal += 1
    return (counted if counted == len(whole) else None), equal


def _rows(n: int) -> str:
    return f"{n:,} row" if n == 1 else f"{n:,} rows"


def first_of(n: int, total: Optional[int]) -> str:
    return f"Showing the first {n:,} of {total:,} rows." if total is not None else f"Showing the first {n:,} rows. There are more."


def left_out(plan: qp.Plan, df: pd.DataFrame) -> list:
    """(column, how many) for rows that “is not” leaves out because they are blank there. They meet every other condition."""
    out = []
    for f in plan.filters:
        if f.op in ("!=", "not_in"):
            keep = df[f.column].isna().to_numpy(dtype=bool)
            for g in plan.filters:
                if g.column != f.column:
                    keep = keep & plan_verify._filter_mask(g, df[g.column])
            if n := int(np.count_nonzero(keep)):
                out.append((f.column, n))
    return list(dict.fromkeys(out))


def without_name(plan: qp.Plan, frame: pd.DataFrame) -> list:
    """The columns of the groups in which a group that is shown has no name."""
    return [i.out for i in plan.select if i.agg is None and i.column in plan.group_by and frame[i.out].isna().any()]


def remarks(plan: qp.Plan, df: pd.DataFrame, frame: pd.DataFrame, question: str) -> Remarks:
    said, total, is_cut = [], None, False
    if found := cut(plan, df, frame):
        size, equal = found
        if plan.limit > 1 and (plan.limit == qp.DEFAULT_LIMIT or not _asked_for(plan.limit, question)):
            total, is_cut = size, True
        if equal:
            said.append(f"{equal:,} more row{' has' if equal == 1 else 's have'} the same value of {' and '.join(b for b, _ in plan.order_by)} as the last one shown.")
    for column, n in left_out(plan, df):
        said.append(f"{_rows(n)} with nothing in {column} {'is' if n == 1 else 'are'} not counted: a condition with “not” leaves out blanks.")
    for column in without_name(plan, frame):
        said.append(f"The group without a name holds the rows with nothing in {column}.")
    return Remarks(said, total, is_cut)
