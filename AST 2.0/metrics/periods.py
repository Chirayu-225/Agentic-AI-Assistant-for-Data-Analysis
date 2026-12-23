"""
periods.py - days, weeks and months: which one a date belongs to, the one before, and the same one a year earlier.

    starts(dates, period)        the first day of the period of every date, computed twice (pandas, DuckDB). Raises PeriodMismatch
    step(start, period, n)       n periods later, or earlier
    year_before(start, period)   the period to compare with: the same month, or the week or the day 52 weeks earlier
    finished(start, period, complete_to)
    name(start, period)          "week of 14 Dec 2026"

Weeks begin on Monday and months are calendar months. A time of day does not count. Because both engines of a query plan would share
the column that is made here, it has this second check of its own.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

DAY, WEEK, MONTH = "day", "week", "month"
PERIODS = (DAY, WEEK, MONTH)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class PeriodMismatch(RuntimeError):
    """Two ways to find the period of a date do not agree, so nothing may be computed with it."""


def start_of(day: date, period: str) -> date:
    if period == DAY:
        return day
    if period == WEEK:
        return day - timedelta(days=day.weekday())
    if period == MONTH:
        return day.replace(day=1)
    raise ValueError("no such period")


def _with_pandas(dates: pd.Series, period: str) -> pd.Series:
    days = dates.dt.normalize()
    if period == WEEK:
        return days - pd.to_timedelta(days.dt.weekday, unit="D")
    if period == MONTH:
        return days - pd.to_timedelta(days.dt.day - 1, unit="D")
    return days


def _with_duckdb(days: pd.Series, period: str) -> pd.Series:
    import duckdb
    con = duckdb.connect(":memory:")
    try:
        con.register("d", pd.DataFrame({"day_": days}))
        con.execute("SET enable_external_access=false")
        return con.execute(f"SELECT CAST(date_trunc('{period}', day_) AS TIMESTAMP) AS s FROM d").df()["s"]
    finally:
        con.close()


def starts(dates: pd.Series, period: str) -> pd.Series:
    """Blank dates stay blank. The second computation looks at every different date once."""
    if period not in PERIODS:
        raise ValueError("no such period")
    dates = dates.astype("datetime64[us]")
    out = _with_pandas(dates, period)
    known = pd.DataFrame({"at": dates, "s": out}).dropna(subset=["at"]).drop_duplicates()
    if len(known) and not np.array_equal(known["s"].to_numpy("datetime64[us]"), _with_duckdb(known["at"].reset_index(drop=True), period).to_numpy("datetime64[us]")):
        raise PeriodMismatch(period)
    if out.isna().sum() != dates.isna().sum():
        raise PeriodMismatch(period)
    return out


def step(start: date, period: str, n: int = 1) -> date:
    if period == MONTH:
        month = start.year * 12 + start.month - 1 + n
        return date(month // 12, month % 12 + 1, 1)
    return start + timedelta(days=n * (7 if period == WEEK else 1))


def end_of(start: date, period: str) -> date:
    """Its last day."""
    return step(start, period) - timedelta(days=1)


def year_before(start: date, period: str) -> date:
    """52 weeks for a week and a day, so that a Monday is compared with a Monday, also in a year with 53 weeks."""
    return step(start, MONTH, -12) if period == MONTH else start - timedelta(days=364)


def finished(start: date, period: str, complete_to: date) -> bool:
    return end_of(start, period) <= complete_to


def every(first: date, last: date, period: str) -> list[date]:
    out = []
    while first <= last:
        out.append(first)
        first = step(first, period)
    return out


def words(day: date) -> str:
    return f"{day.day} {_MONTHS[day.month - 1]} {day.year}"


def name(start: date, period: str) -> str:
    return f"{_MONTHS[start.month - 1]} {start.year}" if period == MONTH else ("week of " if period == WEEK else "") + words(start)
