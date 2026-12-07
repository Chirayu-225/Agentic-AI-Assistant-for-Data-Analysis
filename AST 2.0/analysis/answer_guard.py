"""
Two ways an answer can mislead while its arithmetic is right, checked in code.

  * An invented name: a bare COUNT(*) called "total_orders" when nothing says the rows
    are orders. Output names may only use words from the question or the column names;
    a count of rows is "row_count" unless the QUESTION names what is being counted.
  * A substitute computation: a row count, or the whole table back, for a question that
    asked for neither. The user gets a plain "could not turn that into a calculation"
    with questions that can be answered, never the substitute.
"""
from __future__ import annotations

import dataclasses
import re

import pandas as pd

# Words that describe the arithmetic, not the subject.
_GENERIC = {
    "row", "count", "total", "sum", "avg", "average", "mean", "min", "max", "median", "minimum", "maximum",
    "number", "num", "no", "of", "distinct", "unique", "per", "by", "the", "all", "value", "n", "in", "for",
    "and", "highest", "lowest", "largest", "smallest", "top", "bottom", "overall", "combined",
}

_ASKS_COUNT = re.compile(
    r"\b(how many|how much data|how big|how large|how long|how often|counts?|number of|no\. of|rows?|records?|"
    r"entries|size|volume|frequency|occurrences?|total\s+\w+s)\b")
_ASKS_ROWS = re.compile(
    r"\b(show|list|display|view|see|print|open|rows?|records?|entries|table|preview|sample|export|sort(?:ed)?|"
    r"order(?:ed)?\s+by|first|last|everything|which|find|get|filter)\b")


def _words(text: str) -> list[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text))
    out = []
    for w in re.findall(r"[a-z]+|[0-9]+", text.lower()):
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def honest_plan(plan, question: str, df: pd.DataFrame):
    """The same plan with any output name that claims too much replaced."""
    asked = set(_words(question))
    in_columns = {w for c in df.columns for w in _words(c)}
    taken = {str(c) for c in df.columns}
    renamed: dict[str, str] = {}
    items, used = [], set()
    for item in plan.select:
        domain = [w for w in _words(item.out) if w not in _GENERIC]
        out = item.out
        if item.agg == "count" and item.column is None:
            if not domain or any(w not in asked for w in domain):
                out = "row_count"
        elif item.out != item.column and any(w not in asked and w not in in_columns for w in domain):
            out = item.column if item.agg is None else f"{item.agg}_{item.column}"
        base, k = out, 2
        while out in used or (out in taken and not (item.agg is None and out == item.column)):
            out, k = f"{base}_{k}", k + 1
        used.add(out)
        renamed[item.out] = out
        items.append(dataclasses.replace(item, out=out))
    order = tuple((renamed.get(by, by), direction) for by, direction in plan.order_by)
    return dataclasses.replace(plan, select=tuple(items), order_by=order)


def plan_is_substitute(plan, question: str, default_limit: int) -> bool:
    """True when the plan is only "count the rows" or "return the rows" and the question asked for neither."""
    if plan.filters or plan.group_by:
        return False
    q = question.lower()
    if len(plan.select) == 1 and plan.select[0].agg == "count" and plan.select[0].column is None:
        return not _ASKS_COUNT.search(q)
    if all(i.agg is None for i in plan.select) and not plan.order_by and plan.limit == default_limit:
        asked = set(_words(question))
        names_a_column = any(set(_words(i.column)) & asked for i in plan.select)
        return not (_ASKS_ROWS.search(q) or names_a_column)
    return False


def result_is_substitute(value, question: str, df: pd.DataFrame) -> bool:
    """The same test for model-written code, judged on what it returned."""
    q = question.lower()
    if isinstance(value, pd.DataFrame):
        same = value.shape == df.shape and [str(c) for c in value.columns] == [str(c) for c in df.columns]
        return same and value.reset_index(drop=True).equals(df.reset_index(drop=True)) and not _ASKS_ROWS.search(q)
    if isinstance(value, bool) or not pd.api.types.is_integer(value):
        return False
    return int(value) == len(df) and not _ASKS_COUNT.search(q)


def suggest_questions(df: pd.DataFrame) -> list[str]:
    """Two or three questions this table can answer, using its real column names."""
    def id_like(name: str) -> bool:
        return "id" in _words(name) or str(name).lower().endswith("_id")

    numbers = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])
               and not pd.api.types.is_bool_dtype(df[c]) and not id_like(c)]
    groups = [c for c in df.columns if not pd.api.types.is_numeric_dtype(df[c]) and not id_like(c)
              and 2 <= df[c].nunique() <= 50]
    # a measure such as revenue or amount tends to sit after counts and unit prices
    number = numbers[-1] if numbers else None
    out = []
    if number is not None and groups:
        out.append(f"What is the total {number} by {groups[0]}?")
    if number is not None:
        out.append(f"What is the average {number}?")
    if groups:
        out.append(f"How many rows are there for each {groups[-1]}?")
    for spare in ("How many rows are there?", "What columns are there?"):
        if len(out) < 2:
            out.append(spare)
    return out[:3]


def unmappable_response(df: pd.DataFrame) -> dict:
    questions = suggest_questions(df)
    listed = " ".join(f"“{q}”" for q in questions)
    return {
        "success": False, "resultType": "error", "resultData": None, "unmappable": True,
        "suggestions": questions,
        "error": f"I couldn't turn that into a calculation on this data. You could ask: {listed}",
    }
