"""
why.py - where a change is, and what may come next, for the page of a metric. Everything here is computed; nothing asks an AI.

    where(space, feed, metric, period, start, against)     the facts of one change. Raises Refused
    outlook(found, metric, period)                         the forecast from the values that were computed, or the reason why there is none

First "is it the data?": how many rows, repeated rows, blanks, rows without a date, new spellings, a changed definition or a cleaned file.
Then "where is it?": the change in parts, for each column the metric may be split by (metrics/breakdown.py).

The two values are the ones on the page. When the breakdown comes to another whole, it is not shown.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Optional

import pandas as pd

from metrics import breakdown, catalogue, definition as defs, forecast, notices, periods, source, unusual, values
from monitoring import words
from storage import feeds, metric_rows, versions

SHOWN = 8                           # groups of a split; the others are one line
BEFORE, YEAR = "before", "year"
PRIVATE = "This column holds personal data, so its groups are not shown."
NOTE = "This shows where the change is, not what caused it."
MOST_SPELLINGS = 5


class Refused(ValueError):
    """str(e) is written for the user."""


def _same(a: Optional[float], b: Optional[float]) -> bool:
    return a is b or (a is not None and b is not None and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9))


def _side(v: values.Value, period: str) -> dict:
    return {"start": v.start.isoformat(), "name": periods.name(v.start, period), "value": v.value, "rows": v.rows}


def where(space, feed: feeds.Feed, metric: metric_rows.Metric, period: str, start: Optional[date] = None, against: str = BEFORE, splits: bool = True) -> dict:
    found = catalogue.series(space, feed, metric, period)
    if found.problem:
        raise Refused(found.problem)
    by_start = {v.start: v for v in found.values}
    if not by_start:
        raise Refused(f"No {period} is finished in this data yet.")
    after = by_start.get(start or found.values[-1].start)
    if after is None:
        raise Refused(f"This {period} is not finished in this data, or is not in it.")
    before = by_start.get(periods.year_before(after.start, period) if against == YEAR else periods.step(after.start, period, -1))
    if before is None:
        raise Refused(f"The data does not hold the {period} to compare with.")
    d = defs.read(metric.definition)
    dataset, _ = catalogue.current(space, feed)
    table = source.read(space, dataset)
    private = catalogue.personal(space, dataset, table.columns)         # marked since the metric was made, perhaps
    out = {"period": period, "against": against, "before": _side(before, period), "after": _side(after, period), "unit": d.unit, "name": metric.name, "version": metric.version_no, "cleaning": notices.of_feed(space, feed, metric.definition),
           "data": _data(space, dataset, metric, d, table, found, before, after, period, private), "splits": [{"column": column, "withheld": PRIVATE} if column in private else _split(table, d, period, column, before, after) for column in d.splits] if splits else [], "note": NOTE}
    out["splits"].sort(key=lambda s: ("withheld" in s, -s.get("share", 0.0)))
    out["sentence"] = words.changed(metric.name, before.value, after.value, d.unit, before.start, after.start, period)
    return out


def slots(found: dict) -> dict[str, dict[str, str]]:
    """The facts of where() for the writer: the change, and the largest part for each column."""
    before, after = found["before"], found["after"]
    first = words.slots(found["name"], found["unit"], before["value"], after["value"], *(s["name"] if found["period"] == periods.WEEK else f"{found['period']} {s['name']}" for s in (before, after)))
    if "change" not in first:
        return {}
    parts = [s["sentence"] for s in found["splits"] if "withheld" not in s and s.get("addsUp")]
    return {"c1": first, **{f"s{i}": {"where": words.inside(text)} for i, text in enumerate(parts, 1)}}


def told(found: dict) -> list[str]:
    """The same in whole sentences, without AI."""
    parts = [s["sentence"] for s in found["splits"] if "withheld" not in s]
    return [found["sentence"], *parts, *([found["note"]] if parts else [])]


# ── where is it ──────────────────────────────────────────────────────────────

def _split(table: pd.DataFrame, d: defs.Definition, period: str, column: str, before: values.Value, after: values.Value) -> dict:
    try:
        groups, whole = values.in_groups(table, d, period, column, [before.start, after.start])
        found = breakdown.explain(d, groups[before.start], groups[after.start], whole[before.start], whole[after.start])
    except breakdown.Withheld as e:
        return {"column": column, "withheld": str(e)}
    except values.NotVerified:
        return {"column": column, "withheld": catalogue.NOT_VERIFIED}
    except defs.Unusable as e:
        return {"column": column, "withheld": str(e)}
    if not _same(found.before, before.value) or not _same(found.after, after.value):
        return {"column": column, "withheld": "The groups do not come to the value above, so they are not shown."}
    shown, rest = found.pieces[:SHOWN], found.pieces[SHOWN:]
    out = {"column": column, "addsUp": found.adds_up, "groups": [{"name": p.group, "before": p.before, "after": p.after, "part": p.part, "itself": p.itself, "size": p.size, "state": p.state} for p in shown],
           "others": {"count": len(rest), "part": math.fsum(p.part for p in rest) if found.adds_up and rest else None} if rest else None, "share": found.held_by_three if found.adds_up else 0.0}
    out["sentence"] = words.split(column, found, d.unit)
    return out


# ── is it the data ───────────────────────────────────────────────────────────

def _data(space, dataset, metric, d: defs.Definition, table: pd.DataFrame, found: catalogue.Series, before: values.Value, after: values.Value, period: str, private: set) -> list[dict]:
    out = []
    say = lambda code, text: out.append({"code": code, "text": text})
    n = lambda count, one, many: f"{count:,} {one if count == 1 else many}"
    first = lambda text: text[:1].upper() + text[1:]
    in_words = lambda start: words.the(start, period)
    past = [v.rows for v in found.values if v.start < after.start]
    try:
        low, high = unusual.band(past)
        if not low <= after.rows <= high:
            say("rows", f"{first(in_words(after.start))} has {n(after.rows, 'row', 'rows')}. Usually it is between {max(0, math.ceil(low)):,} and {math.floor(high):,}. Some data may be missing or be there twice.")
    except unusual.TooLittle:
        if after.rows == 0:
            say("rows", f"{first(in_words(after.start))} has no rows.")
    starts = periods.starts(table[d.date], period)
    old, new = (table[starts == pd.Timestamp(v.start)] for v in (before, after))
    try:
        repeated = int(new.duplicated().sum()), int(old.duplicated().sum())
        if repeated[0] > repeated[1]:
            say("repeated", f"{n(repeated[0], 'row is an exact copy of another one', 'rows are exact copies of others')} in {in_words(after.start)}, and {repeated[1]:,} in {in_words(before.start)}. Rows that are there twice count twice.")
    except TypeError:                                       # a column with values that cannot be compared
        pass
    for column in d.columns:
        if column == d.date or not len(new) or not len(old):
            continue
        blank = lambda t: t[column].isna().mean()
        if blank(new) - blank(old) >= 0.05 and new[column].isna().sum() >= 3:
            say("blank", f"{column} is blank in {blank(new):.0%} of the rows of {in_words(after.start)}, and in {blank(old):.0%} of {in_words(before.start)}.")
    if found.without_date:
        say("no_date", f"{n(found.without_date, 'row has no date and is', 'rows have no date and are')} in no {period}.")
    for column in dict.fromkeys([*d.splits, *(c for c, op, v in d.filters if isinstance(v, (str, tuple)))]):
        if column in private:
            continue
        for text in _spellings(table[column], starts < pd.Timestamp(after.start), starts == pd.Timestamp(after.start)):
            say("spelling", f"{column} has a new spelling: {text}. They count as different values.")
    if metric.version_no > 1:
        say("definition", f"The definition was changed on {periods.words(metric.changed_at.date())}. Every value here is computed with the new one.")
    if dataset.version is not None and not dataset.version.is_original:
        steps = [v for v in versions.history(space, dataset.id) if v.number > 1]
        say("cleaned", f"The current file was changed in the app {n(len(steps), 'time', 'times')}: {', '.join(dict.fromkeys(v.words[:1].lower() + v.words[1:] for v in steps[:4]))}.")
    return out


def _spellings(column: pd.Series, known: pd.Series, now: pd.Series) -> list[str]:
    """New values that differ from a known one only in capital letters, spaces or a full stop. Those of an uploaded file are made one
    when it is read; this finds the ones in a table that was changed in the app since."""
    if column.dtype != object and not isinstance(column.dtype, pd.StringDtype):
        return []
    plain = lambda v: "".join(c for c in v.casefold() if c.isalnum())
    names = lambda rows: {v for v in rows.dropna().unique() if isinstance(v, str) and v.strip()}
    old, new = names(column[known]), names(column[now])
    by_plain: dict = {}
    for v in sorted(old):
        by_plain.setdefault(plain(v), v)
    found = [f"“{v}” beside “{by_plain[plain(v)]}”" for v in sorted(new - old) if plain(v) and plain(v) in by_plain]
    return found[:MOST_SPELLINGS]


# ── what may come next ───────────────────────────────────────────────────────

def _floor(d: defs.Definition) -> Optional[float]:
    """0 for what cannot be below it whatever the data holds: a count, or one count divided by another."""
    return 0.0 if all(p.agg in (defs.COUNT, defs.DISTINCT) for p in (d.calculation, d.below) if p) else None


def outlook(found: catalogue.Series, metric: metric_rows.Metric, period: str) -> dict:
    d = defs.read(metric.definition)
    if found.problem or not found.values:
        return {"why": found.problem or f"No {period} is finished in this data yet."}
    try:
        said = forecast.ahead([v.value for v in found.values], period, _floor(d))
    except forecast.NoForecast as e:
        return {"why": str(e)}
    last = found.values[-1].start
    steps = [{"start": (at := periods.step(last, period, i)).isoformat(), "name": periods.name(at, period), "value": s.value, "low": s.low, "high": s.high, "tests": s.tests} for i, s in enumerate(said.steps, 1)]
    return {"steps": steps, "method": said.words, "typicalError": said.typical_error, "assumes": forecast.ASSUMES, "sentence": words.expected(metric.name, steps[0], said, d.unit, periods.step(last, period), period)}
