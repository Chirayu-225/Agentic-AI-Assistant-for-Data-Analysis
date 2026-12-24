"""
date_text.py - reads date TEXT one value at a time, with rules that do not change between pandas versions.

Why this exists: pandas 3 reads a date written without a year ("May-25", "Mar 5") as year 1 (0001-05-25), where older pandas
filled in the current year. That value cannot be stored in the nanosecond date column the cleaner builds, so the whole
cleaning step stopped with an AssertionError. A guess about the year was never right either way.

What is read, in plain words:
  full dates   2025-07-15, 2025/07/15, 15 Jul 2025, 15-Jul-25, Jul 15 2025, July 15, 2025 (an optional time after the date)
  month+year   2025-07, 07/2025, Jul 2025, July 2025, Jul-2025   -> the first day of that month
  "May-25"     could be May 2025 or the 25th of May: it is read as May 2025 only when the column's other values show a
               month-and-year pattern; otherwise it is reported as ambiguous and NOT guessed
  anything else is not a date this module will make up: it is counted as unreadable
Numeric day/month/year dates (05/03/2026) are decided for the whole column by data_cleaning.cleaning, not here.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import NamedTuple

import pandas as pd
from pandas.errors import OutOfBoundsDatetime as OutOfBounds

_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
MONTH_WORD = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?"
              r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_TIME = r"(?:[ T]+(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?:\s*([AaPp])\.?[Mm]\.?)?)?"

_ISO = re.compile(rf"^(\d{{4}})[-/.](\d{{1,2}})[-/.](\d{{1,2}}){_TIME}$")
_YEAR_MONTH = re.compile(r"^(\d{4})[-/.](\d{1,2})$")
_MONTH_YEAR = re.compile(r"^(\d{1,2})[-/.](\d{4})$")
_NAME_YEAR = re.compile(rf"^({MONTH_WORD})\.?(?:\s*[-/,]\s*|\s+)(\d{{4}})$", re.I)
_NAME_APOSTROPHE = re.compile(rf"^({MONTH_WORD})\.?\s*['\u2019](\d{{2}})$", re.I)
_NAME_DAY_YEAR = re.compile(rf"^({MONTH_WORD})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}}){_TIME}$", re.I)
_DAY_NAME_YEAR = re.compile(rf"^(\d{{1,2}})(?:st|nd|rd|th)?[-\s/.]+({MONTH_WORD})\.?,?[-\s/.]+(\d{{4}}|\d{{2}}){_TIME}$", re.I)
_NAME_NN = re.compile(rf"^({MONTH_WORD})\.?[-\s/]+(\d{{2}})$", re.I)          # May-25: a year or a day?
LOOKS_LIKE_MONTH_YEAR = (rf"{MONTH_WORD}\.?(?:\s*[-/,]\s*|\s+)\d{{4}}|\d{{4}}[-/]\d{{1,2}}|\d{{1,2}}[-/]\d{{4}}"
                         rf"|{MONTH_WORD}\.?[-\s/]+\d{{2}}")

FULL, MONTH, TWO_DIGIT, CENTURY, UNREADABLE = "full", "month", "two_digit", "century", "unreadable"
MIN_MONTHS_FOR_PATTERN = 3
MAX_YEAR_SPREAD = 10


class Reading(NamedTuple):
    values: pd.Series                  # datetime64[ns], NaT where nothing was read
    ambiguous: pd.Series               # bool: May-25 style values that were not guessed
    unreadable: pd.Series              # bool: values that are not a date this module reads
    note: str                          # plain words for the cleaning report ("" if nothing to say)


def _stamp(y, m, d=1, hh=0, mi=0, ss=0):
    """A nanosecond Timestamp, or None when the date does not exist or is outside what the date column can hold."""
    try:
        return pd.Timestamp(datetime(int(y), int(m), int(d), int(hh), int(mi), int(ss))).as_unit("ns")
    except (ValueError, OverflowError, OutOfBounds):
        return None


def _clock(parts):
    hh, mi, ss, ap = parts
    if hh is None:
        return 0, 0, 0
    hh, mi, ss = int(hh), int(mi), int(ss or 0)
    if ap:
        if not 1 <= hh <= 12:
            return None
        hh = hh % 12 + (12 if ap.lower() == "p" else 0)
    return (hh, mi, ss) if hh < 24 and mi < 60 and ss < 60 else None


clock_of = _clock


_FRACTION = re.compile(r"(:\d{2})\.(\d+)")


def fraction(t: str) -> tuple:
    """-> (the text without the fraction of its second, that fraction in microseconds, what microseconds cannot hold)"""
    m = _FRACTION.search(t)
    if m is None:
        return t, 0, False
    return t[:m.start(2) - 1] + t[m.end():], int((m[2] + "000000")[:6]), bool(m[2][6:].strip("0"))


def two_digit_year(yy: int, years=()) -> int | None:
    """The year that a number of two digits stands for. With the four-digit years of the file known, the one century that comes
    within ten years of them. Without that, 00 to 29 is this century, and anything higher is not guessed: 47 can be a person's
    year of birth or a year in the future. No clock is used, so the same file always reads the same."""
    if years:                                    # a file that has only years such as 26 and 32 is a run around 2026
        fits = [c + yy for c in (1900, 2000) if min(years) - MAX_YEAR_SPREAD <= c + yy <= max(years) + MAX_YEAR_SPREAD]
        if len(fits) == 1:
            return fits[0]
    return 2000 + yy if yy < 30 else None


_LAST_TWO = re.compile(r"[-\s/.'\u2019](\d{2})$")


def low_years(numbers) -> frozenset:
    """The years that the numbers 00 to 29 stand for, as evidence for the higher ones beside them (Jan-28, Jan-32)."""
    return frozenset(2000 + n for n in numbers if n < 30)


def classify(value: str, years=()):
    """-> (kind, Timestamp or None, month number or None, two-digit number or None)."""
    t, micro, _ = fraction(" ".join(str(value).split()))
    kind, ts, *more = _classify(t, years)
    return kind, ts + pd.Timedelta(microseconds=micro) if micro and ts is not None else ts, *more


def _classify(t: str, years):
    if (m := _ISO.match(t)):
        clock = _clock(m.groups()[3:])
        ts = _stamp(m.group(1), m.group(2), m.group(3), *clock) if clock else None
        return (FULL, ts, None, None) if ts is not None else (UNREADABLE, None, None, None)
    if (m := _YEAR_MONTH.match(t)):
        ts = _stamp(m.group(1), m.group(2))
        return (MONTH, ts, None, None) if ts is not None else (UNREADABLE, None, None, None)
    if (m := _MONTH_YEAR.match(t)):
        ts = _stamp(m.group(2), m.group(1))
        return (MONTH, ts, None, None) if ts is not None else (UNREADABLE, None, None, None)
    if (m := _NAME_YEAR.match(t)):
        ts = _stamp(m.group(2), _MONTHS[m.group(1)[:3].lower()])
        return (MONTH, ts, None, None) if ts is not None else (UNREADABLE, None, None, None)
    if (m := _NAME_APOSTROPHE.match(t)):
        year = two_digit_year(int(m.group(2)), years)
        if year is None:
            return CENTURY, None, None, None
        ts = _stamp(year, _MONTHS[m.group(1)[:3].lower()])
        return (MONTH, ts, None, None) if ts is not None else (UNREADABLE, None, None, None)
    if (m := _NAME_DAY_YEAR.match(t)):
        clock = _clock(m.groups()[3:])
        ts = _stamp(m.group(3), _MONTHS[m.group(1)[:3].lower()], m.group(2), *clock) if clock else None
        return (FULL, ts, None, None) if ts is not None else (UNREADABLE, None, None, None)
    if (m := _DAY_NAME_YEAR.match(t)):
        year = two_digit_year(int(m.group(3)), years) if len(m.group(3)) == 2 else int(m.group(3))
        if year is None:
            return CENTURY, None, None, None
        clock = _clock(m.groups()[3:])
        ts = _stamp(year, _MONTHS[m.group(2)[:3].lower()], m.group(1), *clock) if clock else None
        return (FULL, ts, None, None) if ts is not None else (UNREADABLE, None, None, None)
    if (m := _NAME_NN.match(t)):
        return TWO_DIGIT, None, _MONTHS[m.group(1)[:3].lower()], int(m.group(2))
    return UNREADABLE, None, None, None


def _other_way(value: str):
    """A date written another way ('2026-03-05T10:00:00Z', '5th March 2026 10:30'): pandas reads it value by value, and the
    result is kept only when the text names a four-digit year and the date fits the date column."""
    if not re.search(r"\d{4}", value) or not re.search(r"[A-Za-z]|[-/.:]", value):
        return None                         # a bare number such as 2025 is not a date
    try:
        ts = pd.Timestamp(value)
        if ts.tzinfo is not None:
            ts = ts.tz_localize(None)           # the local day as written: in UTC a sale near midnight would move to another day
        return ts.as_unit("ns") if 1678 < ts.year < 2262 else None
    except (ValueError, TypeError, OverflowError, OutOfBounds):
        return None


def _month_year_pattern(kinds: dict) -> str:
    """'' when the column's two-digit month values (May-25) cannot be read as month and year; otherwise the plain reason."""
    two = [(m, n) for k, _, m, n in kinds.values() if k == TWO_DIGIT]
    if not two:
        return ""
    if any(k == MONTH for k, _, _, _ in kinds.values()):
        return "the other values in the column are written as month and year"
    if any(n > 31 for _, n in two):
        return "a number after the month is above 31, so it can only be a year"
    months = {m for m, _ in two}
    numbers = {n for _, n in two}
    if len(months) >= MIN_MONTHS_FOR_PATTERN and 2 * len(numbers) <= len(months) and max(numbers) - min(numbers) <= MAX_YEAR_SPREAD:
        return "several different months share the same one or two numbers, like a run of months in one or two years"
    return ""


def read_dates(text: pd.Series, years=()) -> Reading:
    """Reads every value of `text` (already stripped strings; blanks are ignored) with the rules above. Never raises: a value
    it cannot read is NaT and counted as unreadable."""
    index = text.index
    values = pd.Series(pd.NaT, index=index, dtype="datetime64[ns]")
    ambiguous = pd.Series(False, index=index)
    unreadable = pd.Series(False, index=index)
    if not len(text):
        return Reading(values, ambiguous, unreadable, "")
    uniq = pd.unique(text.astype(str))
    years = years or low_years(int(m.group(1)) for v in uniq if (m := _LAST_TWO.search(v)))
    kinds = {v: classify(v, years) for v in uniq}
    reason = _month_year_pattern(kinds)
    found, amb_examples, old_examples = {}, [], []
    for v, (kind, ts, month, nn) in kinds.items():
        if kind in (FULL, MONTH):
            found[v] = ts
        elif kind == TWO_DIGIT:
            year = two_digit_year(nn, years) if reason else None
            ts = _stamp(year, month) if year else None
            if ts is not None:
                found[v] = ts
            else:
                amb_examples.append(v)
        elif kind == CENTURY:
            old_examples.append(v)
        else:
            ts = _other_way(v)
            if ts is not None:
                found[v] = ts
    as_text = text.astype(str)
    hit = as_text.isin(found.keys())
    if hit.any():
        values.loc[hit] = pd.Series(as_text[hit].map(found), index=as_text[hit].index).astype("datetime64[ns]")
    ambiguous.loc[as_text.isin(amb_examples + old_examples)] = True
    unreadable.loc[~hit & ~ambiguous] = True

    notes = []
    if reason and any(k == TWO_DIGIT for k, _, _, _ in kinds.values()):
        eg = next(v for v, k in kinds.items() if k[0] == TWO_DIGIT)
        notes.append(f"values like '{eg}' were read as month and year because {reason}")
    if old_examples:
        eg = ", ".join(repr(v) for v in old_examples[:3])
        notes.append(f"{int(as_text.isin(old_examples).sum()):,} value(s) such as {eg} have a year of two digits that fits two centuries, "
                     f"so they were not guessed")
    if amb_examples:
        eg = ", ".join(repr(v) for v in amb_examples[:3])
        notes.append(f"{int(as_text.isin(amb_examples).sum()):,} value(s) such as {eg} could be a month and year or a day of the month, "
                     f"and nothing else in the column says which, so they were not guessed")
    return Reading(values, ambiguous, unreadable, "; ".join(notes))
