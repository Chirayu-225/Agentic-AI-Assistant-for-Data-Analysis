"""
date_display.py - dates in result tables read as dates.

A column whose every value falls on midnight has no time of day in it: "2024-11-01T00:00:00" only adds noise, so it is
shown as "2024-11-01". A column where even one value has a time keeps its times, all of them, so no detail is lost.
Only what is displayed changes; the table the calculations use is never touched.
"""
from __future__ import annotations

import datetime as dt

import pandas as pd


def _is_midnight(value) -> bool:
    if isinstance(value, dt.datetime):          # pd.Timestamp is one too
        return (value.hour, value.minute, value.second, value.microsecond,
                getattr(value, "nanosecond", 0)) == (0, 0, 0, 0, 0)
    return isinstance(value, dt.date)


def _day(value: dt.date) -> str:
    return f"{value.year:04d}-{value.month:02d}-{value.day:02d}"


def plain_date(value):
    """One value: a date with no time of day becomes YYYY-MM-DD, anything else comes back unchanged."""
    if value is None or value is pd.NaT or not _is_midnight(value):
        return value
    return _day(value)


def show_plain_dates(df: pd.DataFrame) -> pd.DataFrame:
    """The table with its dates as text: YYYY-MM-DD when the whole column is date-only, date and time otherwise.
    Blanks stay blank. The input is not modified."""
    out = None
    for i in range(df.shape[1]):
        col = df.iloc[:, i]
        if not (pd.api.types.is_datetime64_any_dtype(col) or pd.api.types.is_object_dtype(col)):
            continue
        present = col.dropna()
        if present.empty and pd.api.types.is_object_dtype(col):
            continue
        if not all(isinstance(v, dt.date) for v in present):
            continue                            # dates mixed with other values: leave the column alone
        text = _day if all(_is_midnight(v) for v in present) else (lambda v: v.isoformat())
        out = df.copy(deep=False) if out is None else out
        out.isetitem(i, pd.Series([None if pd.isna(v) else text(v) for v in col], index=df.index, dtype=object))
    return df if out is None else out
