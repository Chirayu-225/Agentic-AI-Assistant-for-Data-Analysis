"""
summaries.py - one calculation for an AI program outside of this app: a plan in the closed language of analysis/query_plan.py, with
less allowed than on the page, computed twice.

    private_columns(table)                        those whose values are never shown, grouped, filtered or counted by value
    summarise(plan, table, private, guarded)      Summary, or Refused with the reason in words

Only plans that summarise are computed: a list of rows is for the page. A table with a private column is about people, so in it
(guarded) a figure stands for at least FEW rows. That makes it hard, not impossible, to work out one person's value from many
calculations: careful comparison of two large groups is left.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import pandas as pd

from analysis import plan_verify, query_plan as qp
from outside import clean_text, leaving
from security import sending
from security.pii_redaction import withheld_columns

FEW = 5
MOST_GROUPED_BY = 3             # more would list rows in all but name
MOST_FIGURES = 12
_NUMBER_SAMPLE, _NUMBER_SHARE = 1000, 0.2
_ROWS, _FILLED = "__rows__", "__filled_%d__"
MOST_SINGLE = 50                # groups of one row, when they are named by a text
SMALL_GROUPS = "small groups together"


class Refused(leaving.NotGiven):
    def __init__(self, text: str):
        super().__init__(text, "calculation")


LISTS_ROWS = "Only summaries are given, such as a count, a sum or an average, also for each group. Open the app to see single rows."
TOO_MANY_GROUPED = f"A calculation can be grouped by at most {MOST_GROUPED_BY} columns."
TOO_MANY_FIGURES = f"A calculation can have at most {MOST_FIGURES} figures."
PRIVATE = "This calculation uses a private column. Its values are never shown, grouped, filtered or counted for an AI program."
ONE_PERSON = "This file has private columns, so the smallest, largest and middle value are not given: each is the value of one row. Ask for an average, a sum or a count."
TOO_FEW = f"This file has private columns, and this calculation would be about fewer than {FEW} rows, or would show them by leaving them out. Ask for a larger group."
ROWS_IN_ALL_BUT_NAME = "Most groups of this calculation would be a single row with its text, so it would list the rows. Group by another column, or open the app."
TOO_MANY_GROUPS = "This calculation has too many groups. Group by another column."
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


# ── private columns ──────────────────────────────────────────────────────────

def _holds_personal_data(s: pd.Series) -> bool:
    if isinstance(s.dtype, pd.CategoricalDtype):
        s = pd.Series(s.cat.categories)
    s = s.dropna()
    if pd.api.types.is_bool_dtype(s.dtype) or pd.api.types.is_datetime64_any_dtype(s.dtype):
        return False
    if pd.api.types.is_numeric_dtype(s.dtype):              # a figure can look like a phone number by chance, so more of them are needed
        some = s.sample(_NUMBER_SAMPLE, random_state=42) if len(s) > _NUMBER_SAMPLE else s
        hits = sum(bool(clean_text.personal(str(int(v)) if float(v).is_integer() else str(v))) for v in some)
        return bool(hits) and hits >= len(some) * _NUMBER_SHARE
    return bool(clean_text.personal("\n".join(str(v) for v in s.unique())))


def private_columns(table: pd.DataFrame) -> list:
    """Marked by somebody, named like personal data, or with personal data in the cells, unless an owner said that it is not private.
    Inside `with sending.rules(...)`, which knows what was marked."""
    held = set(withheld_columns(table.columns))
    return [c for c in table.columns if c in held or (not sending.is_public(c) and _holds_personal_data(table[c]))]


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
        raise Refused(f"This calculation cannot be done: {clean_text.clean(e, clean_text.LONG)[0][:600]}") from None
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


def _refuse_few(plan: qp.Plan, table: pd.DataFrame) -> None:
    left = _count(table, plan.filters)
    if left < FEW:
        raise Refused(TOO_FEW)
    # Without this condition a few more rows would be there. The two calculations together would show what those rows hold.
    for i in range(len(plan.filters)):
        if 0 < _count(table, plan.filters[:i] + plan.filters[i + 1:]) - left < FEW:
            raise Refused(TOO_FEW)


def _refuse_lists(plan: qp.Plan, table: pd.DataFrame) -> None:
    """Grouped by a text that is different in every row, such as a remark, a summary is the list of the rows. A table with one line for each
    month or shop stays possible: it has few groups, or they are named by a date or a number."""
    texts = [g for g in plan.group_by if not (pd.api.types.is_numeric_dtype(table[g].dtype) or pd.api.types.is_datetime64_any_dtype(table[g].dtype))]
    if not texts:
        return
    count = qp.Plan(select=(*(qp.SelectItem(g, None, g) for g in plan.group_by), qp.SelectItem(None, "count", _ROWS)), filters=plan.filters, group_by=plan.group_by, order_by=(), limit=qp.MAX_LIMIT)
    sizes = _run(count, table)[0][_ROWS]
    single = int((sizes == 1).sum())
    if single > MOST_SINGLE and single * 2 > len(sizes):
        raise Refused(ROWS_IN_ALL_BUT_NAME)


# ── small groups ─────────────────────────────────────────────────────────────

def _together(small: pd.DataFrame, plan: qp.Plan, filled: dict) -> dict:
    """One line for all small groups, from their own lines."""
    out = {}
    for item in plan.select:
        if item.agg is None:
            continue
        values = small[item.out]
        if item.agg in ("count", "sum"):
            out[item.out] = values.sum(min_count=1)
        elif item.agg == "avg":
            n = small[filled[item.column]]
            out[item.out] = (values.fillna(0) * n).sum() / n.sum() if n.sum() else None
        else:
            out[item.out] = None            # different values cannot be added up
    return out


def _guarded_groups(plan: qp.Plan, table: pd.DataFrame) -> tuple[pd.DataFrame, bool, str, list]:
    columns = list(dict.fromkeys(i.column for i in plan.select if i.agg in ("sum", "avg")))
    filled = {c: _FILLED % k for k, c in enumerate(columns)}
    more = (qp.SelectItem(None, "count", _ROWS), *(qp.SelectItem(c, "count", name) for c, name in filled.items()))
    frame, checked, sql = _run(replace(plan, select=plan.select + more, limit=qp.MAX_LIMIT), table)
    if len(frame) >= qp.MAX_LIMIT:
        raise Refused(TOO_MANY_GROUPS)
    # The smallest groups, until they are enough rows together. Otherwise the total less the other groups would show a single small one.
    sizes = frame[_ROWS].sort_values(kind="stable")
    before = sizes.cumsum() - sizes
    small = sizes.index[(sizes < FEW) | ((before > 0) & (before < FEW))] if (sizes < FEW).any() else sizes.index[:0]
    few, frame, notes = frame.loc[small], frame.drop(index=small), []
    names = [i.out for i in plan.select]
    frame = frame.head(plan.limit)
    if len(few):
        row = {n: None for n in frame.columns} | _together(few, plan, filled) | {name: few[name].sum() for name in (_ROWS, *filled.values())}
        groups = [i.out for i in plan.select if i.agg is None]
        frame = pd.concat([frame.astype(object), pd.DataFrame([row | {groups[0]: SMALL_GROUPS}]).astype(object)], ignore_index=True)
        notes.append(f"Groups with fewer than {FEW} rows are shown together, because this file has private columns.")
    hidden = False
    for item in plan.select:
        if item.agg in ("sum", "avg"):
            thin = (frame[filled[item.column]] < FEW).to_numpy(dtype=bool)
            if thin.any():
                frame = frame.astype({item.out: object})
                frame.loc[thin, item.out] = None
                hidden = True
    if hidden:
        notes.append(f"A figure that would stand for fewer than {FEW} filled cells is left empty.")
    return frame[names], checked, sql, notes


def summarise(plan, table: pd.DataFrame, private, guarded: bool) -> Summary:
    made = _checked_plan(plan, table, private, guarded)
    notes: list = []
    if guarded:
        _refuse_few(made, table)
    if guarded and made.group_by:
        frame, checked, sql, notes = _guarded_groups(made, table)
    else:
        if made.group_by:
            _refuse_lists(made, table)
        frame, checked, sql = _run(replace(made, limit=min(made.limit, qp.DEFAULT_LIMIT)), table)
        if guarded:
            for item in made.select:
                if item.agg in ("sum", "avg") and _count(table, made.filters + (qp.Filter(item.column, "not_null", None),)) < FEW:
                    raise Refused(TOO_FEW)
    from analysis.analysis_service import _dataframe_to_records          # the figures are written as on the page
    groups, figures = [i.out for i in made.select if i.agg is None], [i.out for i in made.select if i.agg is not None]
    records, total, _ = _dataframe_to_records(frame[groups + figures], leaving.MOST_ROWS + 1)
    of_one_row = {i.out for i in made.select if i.agg in ("min", "max", "median")}          # such a figure is the value of a cell
    rows = [[leaving.group_name(r[g]) for g in groups] + [leaving.group_name(r[f]) if f in of_one_row else r[f] for f in figures] for r in records]
    return Summary(groups, figures, rows, total, checked, made, sql, notes)
