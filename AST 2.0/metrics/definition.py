"""
definition.py - what a metric is: a calculation, or one divided by another, with filters and a date column. A closed form, no formula.

    read(raw)                 the checked form of what the page or the AI sent. Raises Unusable
    fits(definition, table)   whether this table can be used for it: its columns, their types, the splits. Raises Unusable
    from_plan(plan)           the definition behind an answer, for "Turn into a metric". Raises Unusable
    sentence(definition)      the definition in words, always made here, so that what is read is what is computed

Unusable says why in words for the user.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

import pandas as pd

from analysis import query_plan

COUNT, DISTINCT, SUM, AVG, MIN, MAX, MEDIAN = "count", "count_distinct", "sum", "avg", "min", "max", "median"
WORDS = {COUNT: "number of rows", DISTINCT: "number of different values of {}", SUM: "sum of {}", AVG: "average of {}", MIN: "smallest {}", MAX: "largest {}", MEDIAN: "median of {}"}
NUMERIC = (SUM, AVG, MIN, MAX, MEDIAN)
BETTER = ("higher", "lower", "neither")
OPS = {"=": "is {}", "!=": "is filled and is not {}", "<": "is below {}", "<=": "is at most {}", ">": "is above {}", ">=": "is at least {}", "between": "is between {}",
       "in": "is one of {}", "not_in": "is filled and is none of {}", "contains": "contains {}", "is_null": "is blank", "not_null": "is filled"}
MAX_FILTERS, MAX_SPLITS = 10, 5
MIN_GROUPS, MAX_GROUPS = 2, 50


class Unusable(ValueError):
    """str(e) is written for the user."""


@dataclass(frozen=True)
class Part:
    agg: str
    column: Optional[str] = None


@dataclass(frozen=True)
class Definition:
    calculation: Part
    date: str
    below: Optional[Part] = None            # divided by this
    filters: tuple = ()                     # of (column, operator, value)
    better: str = "neither"
    splits: tuple = ()
    unit: str = ""

    @property
    def columns(self) -> list[str]:
        """Every column it reads, each once."""
        used = [self.calculation.column, self.below.column if self.below else None, self.date, *(f[0] for f in self.filters), *self.splits]
        return list(dict.fromkeys(c for c in used if c))

    @property
    def adds_up(self) -> bool:
        """Whether the values of groups add up to the whole."""
        return self.below is None and self.calculation.agg in (SUM, COUNT)

    @property
    def is_rate(self) -> bool:
        """An average or a ratio: a group counts by its share of what is below the line."""
        return self.below.agg in (SUM, COUNT) and self.calculation.agg in (SUM, COUNT) if self.below else self.calculation.agg == AVG

    def to_dict(self) -> dict:
        part = lambda p: {"agg": p.agg, "column": p.column}
        return {"calculation": part(self.calculation), "dividedBy": part(self.below) if self.below else None, "date": self.date, "better": self.better,
                "filters": [{"column": c, "op": op, "value": list(v) if isinstance(v, tuple) else v} for c, op, v in self.filters], "splits": list(self.splits), "unit": self.unit}


def _text(value, what: str, most: int = 500) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > most:
        raise Unusable(f"Choose {what}.")
    return value


def _part(raw, what: str) -> Part:
    if not isinstance(raw, dict) or raw.get("agg") not in WORDS or set(raw) - {"agg", "column"}:
        raise Unusable(f"Choose how {what} is calculated.")
    if raw["agg"] == COUNT:
        if raw.get("column") not in (None, "", "*"):
            raise Unusable("A number of rows has no column. To leave out rows, add a filter.")
        return Part(COUNT)
    return Part(raw["agg"], _text(raw.get("column"), f"the column for {what}"))


def _filter(raw) -> tuple:
    if not isinstance(raw, dict) or raw.get("op") not in OPS or set(raw) - {"column", "op", "value"}:
        raise Unusable("One of the filters is not complete.")
    column, op, value = _text(raw.get("column"), "the column of each filter"), raw["op"], raw.get("value")
    if op in ("is_null", "not_null"):
        return column, op, None
    if op in ("in", "not_in", "between"):
        if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= query_plan.MAX_IN_VALUES or (op == "between" and len(value) != 2):
            raise Unusable(f"The filter on {column} needs {'two values' if op == 'between' else 'at least one value'}.")
        value = tuple(value)
    for v in value if isinstance(value, tuple) else (value,):
        if not isinstance(v, (str, int, float, bool)) or (isinstance(v, str) and len(v) > 500):
            raise Unusable(f"The filter on {column} needs a value.")
    return column, op, value


read_filter = _filter


def read(raw: Any) -> Definition:
    if not isinstance(raw, dict) or set(raw) - {"calculation", "dividedBy", "date", "filters", "better", "splits", "unit"}:
        raise Unusable("This definition is not complete.")
    filters, splits, unit = raw.get("filters") or [], raw.get("splits") or [], raw.get("unit") or ""
    if not isinstance(filters, list) or len(filters) > MAX_FILTERS:
        raise Unusable(f"A metric can have up to {MAX_FILTERS} filters.")
    if not isinstance(splits, list) or len(splits) > MAX_SPLITS or len(set(map(str, splits))) != len(splits):
        raise Unusable(f"Choose up to {MAX_SPLITS} different columns to split by.")
    if not isinstance(unit, str) or len(unit) > 12 or not unit.isprintable() or any(c.isdigit() for c in unit):
        raise Unusable("A unit has up to 12 letters or signs and no digits, such as ₹ or %.")
    if raw.get("better", "neither") not in BETTER:
        raise Unusable("Say whether higher or lower is better, or neither.")
    return Definition(_part(raw.get("calculation"), "the metric"), _text(raw.get("date"), "the date column"), _part(raw["dividedBy"], "the lower part") if raw.get("dividedBy") else None,
                      tuple(_filter(f) for f in filters), raw.get("better", "neither"), tuple(_text(s, "the columns to split by") for s in splits), unit.strip())


_KIND = {"num": "numbers", "str": "text", "bool": "yes and no", "datetime": "dates", "other": "values of different kinds"}


def kind(table: pd.DataFrame, column: str) -> str:
    """num, str, bool, datetime or other. Raises Unusable when there is no such column, or two."""
    at = [i for i, c in enumerate(table.columns) if c == column]
    if len(at) != 1:
        raise Unusable(f"The table has no column {column}." if not at else f"The table has more than one column {column}.")
    return query_plan._kind(table.iloc[:, at[0]])


def types(definition: Definition, table: pd.DataFrame) -> dict[str, str]:
    """What newer data is compared with (monitoring/feeds.py)."""
    return {c: kind(table, c) for c in definition.columns}


def groups_of(table: pd.DataFrame, column: str) -> int:
    """How many different values a column has, blank ones as one."""
    return int(table[column].nunique(dropna=False))


def fits_filter(table: pd.DataFrame, condition: tuple) -> None:
    """Raises Unusable when a filter, (column, op, value), cannot be used on this table."""
    column, op, value = condition
    found = kind(table, column)
    try:
        query_plan.validate_plan({"select": [{"agg": "count"}], "filters": [{"column": "c", "op": op, "value": list(value) if isinstance(value, tuple) else value}]}, pd.DataFrame({"c": table[column]}))
    except query_plan.PlanError:
        raise Unusable(f"The filter on {column} does not fit: the column holds {_KIND[found]}.") from None


def fits(definition: Definition, table: pd.DataFrame, new: bool = True) -> None:
    """`new`: also whether each split has a sensible number of groups. Newer data for a saved metric may have more."""
    kinds = types(definition, table)
    if kinds[definition.date] != "datetime":
        raise Unusable(f"The column {definition.date} holds {_KIND[kinds[definition.date]]}, not dates.")
    for part in filter(None, (definition.calculation, definition.below)):
        if part.agg in NUMERIC and kinds[part.column] != "num":
            raise Unusable(f"The column {part.column} holds {_KIND[kinds[part.column]]}, not numbers.")
        if part.agg == DISTINCT and kinds[part.column] == "other":
            raise Unusable(f"The column {part.column} holds values of different kinds, so they cannot be counted.")
    for condition in definition.filters:
        fits_filter(table, condition)
    for column in definition.splits:
        if kinds[column] not in ("str", "bool", "num"):
            raise Unusable(f"The column {column} holds {_KIND[kinds[column]]}, so it cannot be used to split by.")
        if new and not MIN_GROUPS <= groups_of(table, column) <= MAX_GROUPS:
            raise Unusable(f"The column {column} has {groups_of(table, column):,} different values. To split by it, there must be {MIN_GROUPS} to {MAX_GROUPS}.")


def unknown(wanted: Definition, table: pd.DataFrame) -> tuple:
    """Texts in filters that are nowhere in their column: (column, text)."""
    out = []
    for column, op, value in wanted.filters:
        if op in ("=", "!=", "in", "not_in"):
            there = set(table[column].dropna().tolist())
            out += [(column, v) for v in (value if isinstance(value, tuple) else (value,)) if isinstance(v, str) and v not in there and kind(table, column) == "str"]
    return tuple(out)


def _value(v) -> str:
    return "yes" if v is True else "no" if v is False else f"“{v}”" if isinstance(v, str) else f"{v:,}"


def _part_words(part: Part) -> str:
    return WORDS[part.agg].format(part.column)


def filter_words(column: str, op: str, value, show: bool = True) -> str:
    if not show and op not in ("is_null", "not_null"):
        return f"{column} has certain values"
    many = [_value(v) for v in value] if isinstance(value, tuple) else [_value(value)]
    return f"{column} " + OPS[op].format(" and ".join(many) if op == "between" else ", ".join(many))


def sentence(definition: Definition, show=lambda column: True) -> str:
    """`show`: whether the values of a filter on this column may be written, for a text that goes to the AI."""
    out = _part_words(definition.calculation) + (f", divided by the {_part_words(definition.below)}" if definition.below else "")
    if definition.filters:
        out += ", only rows where " + " and ".join(filter_words(*f, show(f[0])) for f in definition.filters)
    return out[0].upper() + out[1:] + f", by {definition.date}."


def from_plan(plan: Any) -> dict:
    """The raw form of the calculation an answer was computed with. Its groups become splits. What a metric cannot say, such as the ten
    largest rows, is refused, so that a metric never means something else than the answer did."""
    if not isinstance(plan, dict) or not isinstance(plan.get("select"), list):
        raise Unusable("This answer was not saved with its calculation, so it cannot be turned into a metric. Ask the question again.")
    figures = [i for i in plan["select"] if i.get("agg")]
    if len(figures) != 1:
        raise Unusable("Only an answer with exactly one calculated figure can be turned into a metric.")
    what = figures[0]
    if what["agg"] not in WORDS:
        raise Unusable("A metric cannot be calculated in this way.")
    if what["agg"] == COUNT and what.get("column"):         # counts the rows where it is filled in
        filters = [*(plan.get("filters") or []), {"column": what["column"], "op": "not_null"}]
    else:
        filters = list(plan.get("filters") or [])
    return {"calculation": {"agg": what["agg"], "column": None if what["agg"] == COUNT else what.get("column")}, "filters": filters, "splits": [c for c in plan.get("group_by") or [] if isinstance(c, str)][:MAX_SPLITS]}
