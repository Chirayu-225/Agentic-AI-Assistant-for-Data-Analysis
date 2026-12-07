"""
"What is this dataset?" answered from the data itself.

A question that asks what the data is (not for a number from it) has no computation to
plan. Sent to the model it gets a substitute - a row count, or every row - which looks
like an answer and is not one. Those questions are recognised here by their whole
wording and answered with a profile built in code: no model call, and nothing in the
text that is not a fact read from the table.
"""
from __future__ import annotations

import io
import re

import pandas as pd

# What the user may call the thing they uploaded.
_DATA = r"(?:(?:this|that|the|my|our) )?(?:(?:uploaded|whole|entire) )?(?:data ?set|data|file|table|spreadsheet|sheet|csv)"
_THING = rf"(?:{_DATA}|this|that|it)"
# Polite openings that do not change what is asked.
_LEAD = re.compile(r"^(?:(?:hi|hey|hello|so|ok|okay|please|kindly|can you|could you|would you|will you|"
                   r"i want|i need|i would like|i'd like)\s+(?:to\s+(?:see|get|have)\s+)?)+")
_TAIL = re.compile(r"\s+(?:please|for me|to me|here|briefly|in short|in brief)$")

# Every pattern must match the WHOLE question, so "summarise revenue by region" or
# "describe the trend in sales" stay ordinary questions for the planner.
_PATTERNS = [re.compile(p) for p in (
    rf"what (?:is|s) {_DATA}(?: all)?(?: about)?",
    rf"what (?:is|s) (?:this|it) (?:all )?about",
    rf"what (?:is|s) (?:in|inside) {_THING}",
    rf"what (?:does|do) {_THING} (?:contain|show|include|represent|describe|hold|have in it)",
    rf"what (?:kind|sort|type) of (?:data|file|table|information) is (?:this|that|it|in {_THING})",
    rf"what (?:data|information) (?:is|do we have)(?: here| in {_THING})?",
    rf"(?:describe|summari[sz]e|explain|profile|outline) {_THING}",
    rf"tell me (?:more )?about {_THING}",
    rf"(?:(?:give|show|get|provide) (?:me )?)?(?:a |an |the )?(?:quick |brief |short |general |high level )?"
    rf"(?:overview|summary|description|profile)(?: of {_THING})?",
    rf"{_DATA} (?:overview|summary|description|profile)",
    rf"(?:what|which) (?:columns|fields) (?:are there|are in {_THING}|are available|do (?:i|we) have|"
    rf"does {_THING} (?:have|contain|include)|exist)",
    rf"what are the (?:columns|fields|column names)(?: (?:in|of) {_THING})?",
    rf"(?:(?:show|list|give)(?: me)? )?(?:all )?(?:the )?(?:columns|column names|fields)(?: (?:in|of) {_THING})?",
)]

PROFILE_BASIS = "A profile of the data, read directly from the table. Not a cross-checked computation"
MAX_SAMPLES = 3
MAX_SAMPLE_CHARS = 40
_CHUNK_ROWS = 50_000


def is_describe_question(question: str) -> bool:
    q = re.sub(r"[’']s\b", " is", str(question or "").lower())
    q = " ".join(re.sub(r"[^a-z0-9' ]+", " ", q).split())
    q = _TAIL.sub("", _LEAD.sub("", q))
    return any(p.fullmatch(q) for p in _PATTERNS)


def _type_name(series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series):
        return "true/false"
    if pd.api.types.is_integer_dtype(series):
        return "whole number"
    if pd.api.types.is_numeric_dtype(series):
        return "number"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "date"
    return "text"


def _show(value) -> str:
    if isinstance(value, pd.Timestamp):
        text = value.date().isoformat() if value == value.normalize() else value.isoformat(sep=" ")
    else:
        text = " ".join(str(value).split())
    return text if len(text) <= MAX_SAMPLE_CHARS else text[:MAX_SAMPLE_CHARS - 1] + "…"


def _add_samples(samples: list, series: pd.Series) -> None:
    if len(samples) >= MAX_SAMPLES:
        return
    for value in series.dropna().head(1000):
        text = _show(value)
        if text and text not in samples:
            samples.append(text)
            if len(samples) >= MAX_SAMPLES:
                return


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def _response(rows: int, columns: list[dict]) -> dict:
    """`columns`: {name, type, missing, samples, first?, last?} in table order."""
    kinds = [
        ("Number columns", [c["name"] for c in columns if c["type"] in ("number", "whole number")]),
        ("Text columns", [c["name"] for c in columns if c["type"] == "text"]),
        ("Date columns", [c["name"] for c in columns if c["type"] == "date"]),
        ("True/false columns", [c["name"] for c in columns if c["type"] == "true/false"]),
    ]
    sentences = [f"This table has {_plural(rows, 'row')} and {_plural(len(columns), 'column')}."]
    sentences += [f"{label}: {', '.join(names)}." for label, names in kinds if names]
    sentences += [f"{c['name']} runs from {c['first']} to {c['last']}." for c in columns if c.get("first")]
    gaps = [f"{c['name']} ({c['missing']:,})" for c in columns if c["missing"]]
    sentences.append(f"Missing values: {', '.join(gaps)}." if gaps else "No values are missing.")
    table = [{"column": c["name"], "type": c["type"], "missing": c["missing"],
              "sample_values": ", ".join(c["samples"])} for c in columns]
    return {
        "success": True, "resultType": "table", "resultData": table, "error": None,
        "method": "profile", "basis": PROFILE_BASIS, "description": " ".join(sentences),
        "rowsAnalyzed": rows, "resultRows": len(table),
    }


def profile_frame(df: pd.DataFrame) -> dict:
    columns = []
    for i, name in enumerate(df.columns):
        series = df.iloc[:, i]
        col = {"name": str(name), "type": _type_name(series), "missing": int(series.isna().sum()), "samples": []}
        _add_samples(col["samples"], series)
        if col["type"] == "date" and series.notna().any():
            col["first"], col["last"] = _show(series.min()), _show(series.max())
        columns.append(col)
    return _response(len(df), columns)


def profile_large_csv(csv_bytes: bytes, sep: str) -> dict:
    """The same profile for a file too large to load at once: read it in pieces."""
    for encoding in ("utf-8", "latin1"):
        rows, columns = 0, None
        try:
            for chunk in pd.read_csv(io.BytesIO(csv_bytes), sep=sep, encoding=encoding, chunksize=_CHUNK_ROWS):
                if columns is None:
                    columns = [{"name": str(c), "type": None, "missing": 0, "samples": []} for c in chunk.columns]
                rows += len(chunk)
                for i, col in enumerate(columns):
                    series = chunk.iloc[:, i]
                    col["missing"] += int(series.isna().sum())
                    _add_samples(col["samples"], series)
                    if series.notna().any():
                        kind = _type_name(series)
                        if col["type"] in (None, kind):
                            col["type"] = kind
                        elif {col["type"], kind} <= {"number", "whole number"}:
                            col["type"] = "number"
                        else:
                            col["type"] = "text"
            break
        except UnicodeDecodeError:
            if encoding == "latin1":
                raise
    if not columns:
        raise ValueError("the file has no columns")
    for col in columns:
        col["type"] = col["type"] or "text"
    return _response(rows, columns)
