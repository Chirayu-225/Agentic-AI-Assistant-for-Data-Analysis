"""
catalogue.py - the metrics of a workspace: defined on a regular table, computed from its current file, and shown only when checked.

    columns(space, feed)                       what can be chosen in the form
    preview(space, feed, raw)                  the definition in words, its last values, and texts that no row has. Nothing is saved
    from_answer(space, dataset, plan)          the calculation of a saved answer as a definition
    make, change                               saved, and computed at once
    series(space, metric, period)              its values: the kept ones, or computed now. Never writes, so a viewer may ask
    compute(space, feed, metrics, periods)     computes and keeps what is not there yet

A problem with one metric is kept in words with its run. It never becomes a value.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

import pandas as pd

from metrics import definition as defs
from metrics import notices, periods, source, values
from metrics.definition import Definition, Unusable
from security import pii_redaction, sending
from security.question_mask import QuestionMask
from storage import datasets, feeds, metric_rows, policy

PERIODS = (periods.DAY, periods.WEEK, periods.MONTH)
NO_FILE = "This regular table has no current file. Give it one first."
NOT_VERIFIED = "Two ways of computing this did not agree, so no figure is shown."


class Refused(ValueError):
    """str(e) is written for the user."""


@dataclass(frozen=True)
class Series:
    values: list                                # of values.Value, the first period first
    complete_to: date
    without_date: int = 0
    open_rows: int = 0
    problem: str = ""


def personal(space, dataset: datasets.Dataset, columns) -> set:
    """Columns that hold personal data, by their name or because somebody said so. They cannot be used to split by."""
    marks = policy.column_rules(space, [dataset.id]).get(str(dataset.id), {})
    with sending.rules(sending.Rules(private=frozenset(n for n, p in marks.items() if p), public=frozenset(n for n, p in marks.items() if not p))):
        return set(pii_redaction.personal_columns(columns))


PERSONAL = "This holds personal data, such as a name, an email or a number of a person. Write it without that."


def refuse_personal(space, text: str, dataset: Optional[datasets.Dataset] = None, table: Optional[pd.DataFrame] = None) -> None:
    """For a text that is kept and that the AI may get to see. With a table, its personal values are looked for too."""
    held = personal(space, dataset, table.columns) if dataset is not None else set()
    with sending.rules(sending.Rules(private=frozenset(map(str, held)))):
        if pii_redaction.redact_pii(text)[1] or (table is not None and QuestionMask(text, {"": table})):
            raise Refused(PERSONAL)


def current(space, feed: feeds.Feed) -> tuple[datasets.Dataset, feeds.File]:
    dataset = datasets.get(space, str(feed.current.dataset_id)) if feed.current else None
    if dataset is None:
        raise Refused(NO_FILE)
    return dataset, feed.current


def opened(space, feed: feeds.Feed) -> tuple[datasets.Dataset, pd.DataFrame]:
    dataset, _ = current(space, feed)
    return dataset, source.read(space, dataset)


def columns(space, feed: feeds.Feed) -> list[dict]:
    dataset, _ = current(space, feed)
    table = source.read(space, dataset)
    private, out = personal(space, dataset, table.columns), []
    for column in dict.fromkeys(map(str, table.columns)):
        try:
            kind = defs.kind(table, column)
        except Unusable:
            continue
        groups = defs.groups_of(table, column) if kind in ("str", "bool", "num") else 0
        fits = column not in private and defs.MIN_GROUPS <= groups <= defs.MAX_GROUPS
        out.append({"name": column, "kind": kind, "personal": column in private, "maySplit": fits,
                    "values": sorted({values.group_name(v) for v in table[column].dropna().tolist()}) if fits and kind == "str" else []})
    return out


def checked(space, feed: feeds.Feed, raw, table: pd.DataFrame, dataset: datasets.Dataset) -> Definition:
    wanted = defs.read({**raw, "date": feed.date_column} if isinstance(raw, dict) else raw)         # every metric of a regular table counts by the same date
    defs.fits(wanted, table)
    private = personal(space, dataset, table.columns)
    for column in wanted.splits:
        if column in private:
            raise Unusable(f"The column {column} may hold personal data, so it cannot be used to split by.")
    return wanted


def _computed(table: pd.DataFrame, wanted: Definition, period: str, complete_to: date, stopped: str = "") -> Series:
    """`stopped`: why nothing can be computed over time (notices.why_no_dates)."""
    if stopped:
        return Series([], complete_to, problem=stopped)
    try:
        done = values.over_time(table, wanted, period, complete_to)
        return Series(done.values, complete_to, done.without_date, done.open)
    except values.NotVerified:
        return Series([], complete_to, problem=NOT_VERIFIED)
    except Unusable as e:
        return Series([], complete_to, problem=str(e))


def preview(space, feed: feeds.Feed, raw, period: str = periods.WEEK) -> tuple[str, Series, tuple]:
    """The third: texts of filters that no row has, as (column, text)."""
    dataset, file = current(space, feed)
    table = source.read(space, dataset)
    wanted = checked(space, feed, raw, table, dataset)
    return defs.sentence(wanted), _computed(table, wanted, period, file.complete_to, notices.why_no_dates(space, dataset, wanted.date)), defs.unknown(wanted, table)


def from_answer(space, dataset_id, plan) -> tuple[feeds.Feed, Definition]:
    """The calculation of an answer as a definition on the regular table that uses its file. Splits that a metric may not have are left out."""
    raw = defs.from_plan(plan)
    feed = next((f for f in feeds.list_all(space) if any(x.dataset_id == dataset_id for x in f.files) and f.current), None)
    if feed is None:
        raise Refused("A metric needs a regular table. Use this file for one first, on the analysis page.")
    may = {c["name"] for c in columns(space, feed) if c["maySplit"]}
    dataset, table = opened(space, feed)
    return feed, checked(space, feed, {**raw, "splits": [c for c in raw["splits"] if c in may]}, table, dataset)


def make(space, feed: feeds.Feed, name: str, description: str, raw) -> Optional[metric_rows.Metric]:
    dataset, _ = current(space, feed)
    table = source.read(space, dataset)
    wanted = checked(space, feed, raw, table, dataset)
    refuse_personal(space, f"{name}\n{description}", dataset, table)
    made = metric_rows.make(space, feed.id, name, description, wanted.to_dict(), defs.types(wanted, table))
    if made is None:
        return None
    metric = metric_rows.get(space, made)
    if metric is not None:
        _keep(space, feed, metric, table, dataset, PERIODS)
    return metric


def change(space, feed: feeds.Feed, metric: metric_rows.Metric, seen: int, name: str, description: str, raw) -> Optional[metric_rows.Metric]:
    """`seen`: the number of the version the person looked at. `raw` None: only the name and the description."""
    if seen != metric.version_no:
        raise feeds.Refused(metric_rows.CHANGED)
    dataset, _ = current(space, feed)
    table = source.read(space, dataset)
    refuse_personal(space, f"{name}\n{description}", dataset, table)
    if raw is None:
        return metric_rows.get(space, metric.id) if metric_rows.change(space, metric, name, description, None, None) else None
    wanted = checked(space, feed, raw, table, dataset)
    new = wanted.to_dict() != metric.definition
    if not metric_rows.change(space, metric, name, description, wanted.to_dict() if new else None, defs.types(wanted, table)):
        return None
    after = metric_rows.get(space, metric.id)
    if new and after is not None:
        _keep(space, feed, after, table, dataset, PERIODS)
    return after


def _keep(space, feed: feeds.Feed, metric: metric_rows.Metric, table: pd.DataFrame, dataset: datasets.Dataset, wanted_periods) -> None:
    now = feeds.get(space, feed.id)
    if dataset.version is None or now is None or now.current is None or now.current.version_id != dataset.version.id:
        return                                  # newer data came in between: that is computed for itself
    if notices.why_no_dates(space, dataset, metric.definition["date"]):
        return                                  # settled a minute later, perhaps without a new version: so it is said each time and not kept
    done = {}
    for period in wanted_periods:
        if metric_rows.run_of(space, metric.version_id, dataset.version.id, period, now.current.complete_to) is None:
            done[period] = _computed(table, defs.read(metric.definition), period, now.current.complete_to)
    for period, s in done.items():
        metric_rows.keep(space, metric_rows.Run(metric.version_id, dataset.version.id, dataset.id, period, s.complete_to, s.problem, s.without_date, s.open_rows), s.values)


def compute(space, feed: feeds.Feed, metrics: list, wanted_periods=PERIODS, still=lambda: True) -> None:
    """`still`: whether to go on; asked before each metric. The file is read only when something is missing."""
    dataset, file = current(space, feed)
    if dataset.version is None:
        return
    missing = [m for m in metrics if any(metric_rows.run_of(space, m.version_id, dataset.version.id, p, file.complete_to) is None for p in wanted_periods)]
    if not missing:
        return
    table = source.read(space, dataset)
    for metric in missing:
        if not still():
            return
        _keep(space, feed, metric, table, dataset, wanted_periods)


def kept(space, feed: feeds.Feed, metric: metric_rows.Metric, period: str) -> Optional[Series]:
    """What was computed for the current file, or None when nothing was yet."""
    if feed.current is None or feed.current.version_id is None:
        return None
    run = metric_rows.run_of(space, metric.version_id, feed.current.version_id, period, feed.current.complete_to)
    if run is None:
        dataset = datasets.get(space, str(feed.current.dataset_id))
        why = notices.why_no_dates(space, dataset, metric.definition["date"]) if dataset is not None else ""
        return Series([], feed.current.complete_to, problem=why) if why else None
    found = [values.Value(start, value, rows, values.NONE if value is None else values.OK) for start, value, rows in metric_rows.values_of(space, run)]
    return Series(found, run.complete_to, run.without_date, run.open_rows, run.problem)


def series(space, feed: feeds.Feed, metric: metric_rows.Metric, period: str) -> Series:
    found = kept(space, feed, metric, period)
    if found is not None:
        return found
    dataset, file = current(space, feed)
    return _computed(source.read(space, dataset), defs.read(metric.definition), period, file.complete_to, notices.why_no_dates(space, dataset, metric.definition["date"]))
