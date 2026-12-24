"""
summaries.py - one calculation for an AI program outside of this app: a plan in the closed language of analysis/query_plan.py, with
less allowed than on the page, computed twice.

    private_columns(table)                        those whose values are never shown, grouped, filtered or counted by value
    summarise(plan, table, private, guarded, earlier)      Summary, or Refused with the reason in words

Only plans that summarise are computed: a list of rows is for the page. A table with a private column is about people, so in it
(guarded) a figure stands for at least FEW rows, and so does the difference between any two calculations: see _parts(). In a regular table
that holds for the calculations on all of its files together: see _allowed().
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from analysis import plan_verify, query_plan as qp
from outside import leaving
from security import clean_text
from security.private_columns import private_columns          # noqa: F401 - part of these rules, and asked for here

FEW = 5
MOST_GROUPED_BY = 3             # more would list rows in all but name
MOST_FIGURES = 12
_ROWS = "__rows__"
MOST_SINGLE = 50                # groups of one row
SMALL_GROUPS = "small groups together"


class Refused(leaving.NotGiven):
    def __init__(self, text: str):
        super().__init__(text, "calculation")


LISTS_ROWS = "Only summaries are given, such as a count, a sum or an average, also for each group. Open the app to see single rows."
TOO_MANY_GROUPED = f"A calculation can be grouped by at most {MOST_GROUPED_BY} columns."
TOO_MANY_FIGURES = f"A calculation can have at most {MOST_FIGURES} figures."
PRIVATE = "This calculation uses a private column. Its values are never shown, grouped, filtered or counted for an AI program."
ONE_PERSON = "This file has private columns, so the smallest, largest and middle value are not given: each is the value of one row. Ask for an average, a sum or a count."
TOO_FEW = f"This file has private columns, and this calculation would be about fewer than {FEW} rows. Ask for a larger group."
BY_THESE = f"This file has private columns, so for this figure rows can be grouped and chosen only by columns in which every group has at least {FEW} rows, also together: "
CHANGED_LITTLE = (f"This file has private columns, and for this figure it differs in fewer than {FEW} rows from an earlier file of the same regular table. Together the two "
                  "would tell something about single people, so nothing is given.")
BY_NONE = f"This file has private columns, and no column splits it into groups of at least {FEW} rows for this figure. Ask for the whole file, without groups and conditions."
SMALL_VALUE = f"This file has private columns, so a condition on this column can only be equal, not equal, in or not in, with values that have at least {FEW} rows."
ROWS_IN_ALL_BUT_NAME = "Most groups of this calculation would be a single row, so it would list the rows. Group by another column, or open the app."
DISAGREE = "Two independent calculations of this disagreed, so no figure is given."
DID_NOT_RUN = "This calculation did not work. Ask for the description of the dataset, and use its columns."


@dataclass(frozen=True)
class Summary:
    groups: list                # names of the columns that name a group
    figures: list               # names of the calculated columns
    rows: list                  # lists of values, in the order groups + figures
    total: int                  # how many rows there are, also those that are not in the list
    checked: bool               # both calculations agree
    plan: qp.Plan
    sql: str
    notes: list


# ── the plan ─────────────────────────────────────────────────────────────────

def _real_names(plan, columns) -> object:
    """The names as they are in the file. Outside they were cleaned (clean_text.py), so a name may come back a little different."""
    known, by_cleaned = set(columns), {}
    for c in columns:
        by_cleaned.setdefault(clean_text.clean(c)[0], []).append(c)

    def real(name):
        there = by_cleaned.get(name, []) if isinstance(name, str) and name not in known else []
        return there[0] if len(there) == 1 else name

    def fix(value):
        if not isinstance(value, dict):
            return value
        if not value.get("agg") and value.get("as") == value.get("column"):          # as a plan is written in a result. The name of a column can hold a space, a new name cannot
            value = {k: v for k, v in value.items() if k != "as"}
        return {k: real(v) if k in ("column", "by") else v for k, v in value.items()}
    if not isinstance(plan, dict):
        return plan
    out = {k: [fix(v) for v in value] if k in ("select", "filters", "order_by") and isinstance(value, list) else value for k, value in plan.items()}
    if isinstance(out.get("group_by"), list):
        out["group_by"] = [real(g) for g in out["group_by"]]
    return out


def _checked_plan(plan, table: pd.DataFrame, private, guarded: bool) -> qp.Plan:
    try:
        made = qp.validate_plan(_real_names(plan, table.columns), table)
    except qp.PlanError as e:
        said = str(e)
        for c in sorted(map(str, table.columns), key=len, reverse=True):          # a name is written there with its invisible letters as codes
            said = said.replace(repr(c), repr(clean_text.clean(c)[0]))
        raise Refused(f"This calculation cannot be done: {clean_text.clean(said, clean_text.LONG)[0][:600]}") from None
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise Refused(DID_NOT_RUN) from None
    if not any(i.agg for i in made.select):
        raise Refused(LISTS_ROWS)
    if len(made.group_by) > MOST_GROUPED_BY:
        raise Refused(TOO_MANY_GROUPED)
    if sum(i.agg is not None for i in made.select) > MOST_FIGURES:
        raise Refused(TOO_MANY_FIGURES)
    used = {i.column for i in made.select} | {f.column for f in made.filters} | set(made.group_by)
    if used & set(private):
        raise Refused(PRIVATE)
    if guarded and any(i.agg in ("min", "max", "median") for i in made.select):
        raise Refused(ONE_PERSON)
    return made


def _run(plan: qp.Plan, table: pd.DataFrame) -> tuple[pd.DataFrame, bool, str]:
    """(the result, whether the second calculation agrees, the SQL). A disagreement gives nothing."""
    try:
        done = qp.execute_plan(plan, table)
    except qp.PlanExecutionError as e:
        print(f"[outside] a calculation did not run: {type(e.__cause__).__name__}", flush=True)
        raise Refused(DID_NOT_RUN) from None
    status = plan_verify.verify(plan, table, done.frame).status
    if status == "disagreement":
        raise Refused(DISAGREE)
    return done.frame, status == "verified", done.sql


def _count(table: pd.DataFrame, filters: tuple) -> int:
    one = qp.Plan(select=(qp.SelectItem(None, "count", "n"),), filters=filters, group_by=(), order_by=(), limit=1)
    return int(_run(one, table)[0]["n"].iloc[0])


def _is_of_days(s: pd.Series) -> bool:
    return pd.api.types.is_datetime64_any_dtype(s.dtype) and bool((s.dropna() == s.dropna().dt.normalize()).all())


def _refuse_lists(plan: qp.Plan, table: pd.DataFrame) -> None:
    """Grouped by something that is different in every row, such as a remark or an order number, a summary is the list of the rows. A line for
    each day, month or shop stays possible. Looked at with the conditions and without: otherwise a list could be had in small parts."""
    if all(_is_of_days(table[g]) for g in plan.group_by):
        return
    count = qp.Plan(select=(*(qp.SelectItem(g, None, g) for g in plan.group_by), qp.SelectItem(None, "count", _ROWS)), filters=plan.filters, group_by=plan.group_by, order_by=(), limit=qp.MAX_LIMIT)
    for sizes in (_run(count, table)[0][_ROWS], table.groupby(list(plan.group_by), dropna=False, observed=True).size()):
        single = int((sizes == 1).sum())
        if single > MOST_SINGLE and single * 2 > len(sizes):
            raise Refused(ROWS_IN_ALL_BUT_NAME)


def _single_rows(plan: qp.Plan, table: pd.DataFrame) -> set:
    """The groups that are one row."""
    count = replace(plan, select=(*(i for i in plan.select if i.agg is None), qp.SelectItem(None, "count", _ROWS)), order_by=(), limit=qp.MAX_LIMIT)
    frame = _run(count, table)[0]
    return {tuple(map(str, r[:-1])) for r in frame.itertuples(index=False, name=None) if r[-1] == 1}


# ── files about people ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class _Classes:
    codes: np.ndarray           # of each row, which class of the column it is in
    number: int
    small: np.ndarray           # of each row, whether its value has few rows and is in the class of all such values
    named: frozenset            # the values with a class of their own, when there is a class of small ones. Otherwise empty


def _classes(s: pd.Series):
    """The values of a column, those with few rows in one class. None when the column cannot be used: nothing would be left to tell apart."""
    if isinstance(s.dtype, pd.CategoricalDtype):
        s = s.astype(s.cat.categories.dtype)
    codes, values = pd.factorize(s, use_na_sentinel=False)
    counts = np.bincount(codes, minlength=len(values))
    few = int((counts < FEW).sum())
    if not few:
        return _Classes(codes, len(values), np.zeros(len(s), dtype=bool), frozenset())
    if few * 2 > len(s) or not all(isinstance(v, str) or pd.isna(v) for v in values):         # numbers and dates cannot be put together under a name
        return None
    order = np.argsort(counts, kind="stable")
    together = max(few, int(np.searchsorted(np.cumsum(counts[order]), FEW)) + 1)               # with the next one, when the small ones are too few together
    if together >= len(values):
        return None
    place = np.zeros(len(values), dtype=np.int64)
    place[order[together:]] = np.arange(1, len(values) - together + 1)
    return _Classes(place[codes], len(values) - together + 1, place[codes] == 0, frozenset(values[i] for i in order[together:] if isinstance(values[i], str)))


def _parts(classes: dict, stands_for: np.ndarray, fits=lambda columns: True) -> list:
    """The columns that may split this table for one figure: taken one after the other, the coarsest first, as long as every combination of their
    values has no row or at least FEW rows that the figure stands for.

    Every calculation with only these columns is about whole combinations. So whatever is added up or taken away from each other, also by many
    calculations, is about at least FEW rows. That is why the choice depends on the file alone and never on the plan, and why a refusal tells
    nothing about a row."""
    chosen, parts = [], np.zeros(len(stands_for), dtype=np.int64)
    for name, c in sorted(((n, c) for n, c in classes.items() if c is not None), key=lambda x: x[1].number):          # equal ones stay in the order of the file
        both = np.unique(parts * c.number + c.codes, return_inverse=True)[1]
        sizes = np.bincount(both[stands_for])
        if not ((sizes > 0) & (sizes < FEW)).any() and fits([*chosen, name]):
            chosen.append(name)
            parts = both
    return chosen


def _alike(s: pd.Series) -> pd.Series:
    """The values in a form in which the same value is the same in two files."""
    if isinstance(s.dtype, pd.CategoricalDtype):
        s = s.astype(s.cat.categories.dtype)
    if pd.api.types.is_bool_dtype(s.dtype):
        return s.astype(str)
    if pd.api.types.is_numeric_dtype(s.dtype):
        return pd.to_numeric(s, errors="coerce").astype("float64").map(lambda v: "" if pd.isna(v) else repr(float(v)))
    if pd.api.types.is_datetime64_any_dtype(s.dtype):
        return s.map(lambda v: "" if pd.isna(v) else v.isoformat())
    return s.map(lambda v: "" if pd.isna(v) else str(v))


def _far_apart(new: pd.DataFrame, old: pd.DataFrame, by: list, figure) -> bool:
    """Whether the two files differ, for this figure and in every combination of these columns, in no row or in at least FEW. A figure is a
    column, or None for the number of rows. Rows count as the same when the figure and the columns have the same values."""
    def rows(t: pd.DataFrame) -> pd.DataFrame:
        t = t if figure is None else t[t[figure].notna()]
        return pd.DataFrame({**{f"by{i}": _alike(t[c]).to_numpy(dtype=object) for i, c in enumerate(by)}, "figure": "" if figure is None else _alike(t[figure]).to_numpy(dtype=object)}, index=range(len(t)))
    both = pd.concat([rows(new).assign(n=1), rows(old).assign(n=-1)], ignore_index=True)
    places = [f"by{i}" for i in range(len(by))]
    net = both.groupby([*places, "figure"], sort=False)["n"].sum().reset_index()
    net = net.assign(more=net.n.clip(lower=0), less=-net.n.clip(upper=0), place=net.groupby(places, sort=False).ngroup() if places else 0)
    most = net.groupby("place")[["more", "less"]].sum().max(axis=1)
    return not ((most > 0) & (most < FEW)).any()


_known: dict = {}               # what was allowed for a file and a figure: the files do not change


def _allowed(table: pd.DataFrame, private, figure, earlier) -> list | None:
    """The columns that may split this table for this figure (None: the number of rows). None: not even the figure of the whole table may be given.

    earlier: the files of the same regular table that were there before, the oldest first, as (key, function that reads it). An AI program may
    have asked the same about each of them, and what it got can be compared. So a later file gives nothing more than an earlier one did, in no
    class of small values, and only where it differs from each earlier one in no row or in at least FEW. The order is the one in which the
    files were added to the workspace, so the answer depends on the files alone and not on what was asked first."""
    read, given, names = {}, [], None
    held = frozenset(map(str, private))

    def frame(i):
        if i not in read:
            read[i] = table if i == len(earlier) else earlier[i][1]()
        return read[i]
    for i in range(len(earlier) + 1):
        key = (tuple(k for k, _ in earlier[:i + 1]), held, figure) if i < len(earlier) else None
        if key in _known:
            found = _known[key]
        else:
            found = _allowed_in(frame(i), held, figure, [frame(j) for j in given], names)
            if key is not None:
                if len(_known) > 5000:
                    _known.clear()
                _known[key] = found
        if found is not None:
            given.append(i)
            names = set(found) if names is None else names & set(found)
    return None if not given or given[-1] != len(earlier) else found


def _allowed_in(t: pd.DataFrame, held, figure, before: list, names) -> list | None:
    t = t.loc[:, ~t.columns.duplicated(keep=False)]
    if figure is not None and (figure not in t.columns or str(figure) in held):
        return None                                         # it never gave this figure
    stands_for = np.ones(len(t), dtype=bool) if figure is None else t[figure].notna().to_numpy(dtype=bool)
    if stands_for.sum() < FEW or not all(_far_apart(t, old, [], figure) for old in before):
        return None
    classes = {c: _classes(t[c]) for c in t.columns if str(c) not in held and (names is None or c in names)}
    if before:
        classes = {c: k if k is not None and not k.small.any() else None for c, k in classes.items()}
    return _parts(classes, stands_for, lambda columns: all(_far_apart(t, old, columns, figure) for old in before))


def _for_people(plan: qp.Plan, table: pd.DataFrame, private, earlier=()) -> tuple[pd.DataFrame, list]:
    """(the table with its small values under one name, notes), when the plan only uses what _allowed() allows."""
    if len(table) < FEW:
        raise Refused(TOO_FEW)
    allowed = _allowed(table, private, None, earlier)
    if allowed is None:
        raise Refused(CHANGED_LITTLE)
    for column in dict.fromkeys(i.column for i in plan.select if i.agg and i.column):
        if table[column].notna().sum() < FEW:
            raise Refused(TOO_FEW)
        fits = _allowed(table, private, column, earlier)
        if fits is None:
            raise Refused(CHANGED_LITTLE)
        allowed = [c for c in allowed if c in fits]
    used = list(dict.fromkeys((*plan.group_by, *(f.column for f in plan.filters))))
    classes = {c: _classes(table[c]) for c in used if c in allowed}
    if any(c not in allowed for c in used):
        raise Refused(BY_THESE + ", ".join(clean_text.clean(c)[0] for c in allowed[:20]) + "." if allowed else BY_NONE)
    for f in plan.filters:
        named = classes[f.column].named
        if named and not (f.op in ("=", "!=", "in", "not_in") and all(v in named for v in (f.value if isinstance(f.value, tuple) else (f.value,)))):
            raise Refused(SMALL_VALUE)
    joined = [c for c in used if classes[c].small.any()]
    for c in joined:
        table = table.assign(**{c: table[c].astype(object).mask(classes[c].small, SMALL_GROUPS).astype(str)})
    return table, [f"Groups with fewer than {FEW} rows are shown together, because this file has private columns."] if set(joined) & set(plan.group_by) else []


def summarise(plan, table: pd.DataFrame, private, guarded: bool, earlier=()) -> Summary:
    made = _checked_plan(plan, table, private, guarded)
    notes: list = []
    if guarded:
        table, notes = _for_people(made, table, set(private), earlier)
    elif made.group_by:
        _refuse_lists(made, table)
    frame, checked, sql = _run(replace(made, limit=min(made.limit, qp.DEFAULT_LIMIT)), table)
    from analysis.analysis_service import _dataframe_to_records          # the figures are written as on the page
    groups, figures = [i.out for i in made.select if i.agg is None], [i.out for i in made.select if i.agg is not None]
    records, total, _ = _dataframe_to_records(frame[groups + figures], leaving.MOST_ROWS + 1)
    of_one_row = {i.out for i in made.select if i.agg in ("min", "max", "median")}          # such a figure is the value of a cell, and so is
    single = _single_rows(made, table) if any(isinstance(leaving.group_name(r[f]), str) for r in records for f in figures if f not in of_one_row) else set()         # the sum of one row
    names = [tuple(map(str, r)) for r in frame[groups].head(len(records)).itertuples(index=False, name=None)] if groups else [()] * len(records)
    rows = [[leaving.group_name(r[g]) for g in groups] + [leaving.group_name(r[f]) if f in of_one_row or name in single else r[f] for f in figures] for r, name in zip(records, names)]
    return Summary(groups, figures, rows, total, checked, made, sql, notes)
