"""
masked_question.py - the masked question (security/question_mask.py) in the two places where analysis needs more than a text:
a query plan, and a file that is too large to load.
"""
from __future__ import annotations

import io
import re
from typing import Any, Callable

import pandas as pd

from analysis import query_plan as qp
from ingestion import file_reader
from security.pii_redaction import withheld_columns
from security.question_mask import QuestionMask

_CHUNK_ROWS = 200_000


def plan_filler(mask: QuestionMask, df: pd.DataFrame) -> Callable[[Any], Any]:
    """For query_plan.parse_plan: puts the real values into the filters of a plan, before it is checked. An error it raises
    is for the AI, so it never holds a value."""
    def fill(plan: Any) -> Any:
        if not mask or not isinstance(plan, dict) or not isinstance(plan.get("filters"), list):
            return plan
        return {**plan, "filters": [_filled(f, mask, df) if isinstance(f, dict) else f for f in plan["filters"]]}
    return fill


def _filled(f: dict, mask: QuestionMask, df: pd.DataFrame) -> dict:
    column, op, value = f.get("column"), f.get("op"), f.get("value")
    listed = isinstance(value, list)
    texts = [v for v in (value if listed else [value]) if isinstance(v, str)]
    problem = next((p for t in texts if (p := mask.unusable(t))), None)
    if problem:
        raise qp.PlanError(problem)
    if not any(mask.names_in(t) for t in texts):
        return f
    number = isinstance(column, str) and column in df.columns and isinstance(df[column], pd.Series) and pd.api.types.is_numeric_dtype(df[column])
    out = []
    for v in value if listed else [value]:
        names = mask.names_in(v) if isinstance(v, str) else []
        if len(names) == 1 and names[0] == v.strip().upper():
            out += mask.for_column(names[0], str(column), number)
        else:
            out.append(mask.restore_text(v) if names else v)
    if listed or op not in ("=", "!=") or len(out) == 1:
        return {**f, "value": out if listed else out[0]}
    return {**f, "op": "in" if op == "=" else "not_in", "value": out}       # written in more than one way in the data


def unused_value(mask: QuestionMask, raw_plan: str) -> str | None:
    """A reason when the question names a personal value that the plan never uses. The label of the answer then says so."""
    if set(mask.in_question()) - set(mask.names_in(raw_plan)):
        return "the question names a personal value that the query plan does not use, so part of the question may have been ignored"
    return None


def large_file_values(content: bytes, sample: pd.DataFrame, question: str) -> pd.DataFrame:
    """The values of a large file's withheld columns that share a word with the question, as a small table. The file is read
    in pieces, and only when it has such columns."""
    held = [str(c) for c in withheld_columns(sample.columns)]
    words = sorted({w for w in re.findall(r"\w+", question) if len(w) >= 3})
    if not held or not words:
        return pd.DataFrame()
    share = "|".join(map(re.escape, words))
    for encoding in ("utf-8", "latin1"):
        found: dict[str, set] = {c: set() for c in held}
        try:
            for chunk in pd.read_csv(io.BytesIO(content), sep=file_reader.detect_delimiter(content), encoding=encoding, usecols=held,
                                     dtype=str, chunksize=_CHUNK_ROWS):
                for c in held:
                    values = chunk[c].dropna().drop_duplicates()
                    found[c].update(values[values.str.contains(share, case=False, regex=True)])
            break
        except UnicodeDecodeError:
            if encoding == "latin1":
                raise
    return pd.DataFrame({c: pd.Series(sorted(v), dtype=object) for c, v in found.items()})
