"""
facts.py - every figure of a weekly brief, computed and checked before a word is written.

    missing(space, week)             the regular tables of the watched figures whose data does not hold the whole week
    gather(space, week, still)       Gathered: the facts, and what they were computed from. Raises Refused

A brief is about one finished week, Monday to Sunday. What came after it is not looked at, also when the data goes further. A table whose
data ends before is left out only when a person asks for that, and the brief then says so.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable, Optional

from metrics import catalogue, notices, periods
from monitoring import rules, why, words
from storage import brief_rows, feeds, kpi_rows, metric_rows

LOOKED_INTO = 3                         # of the largest changes: where they are
MOST_ALERTS = 20
NOTHING_WATCHED = "A brief is about the watched figures. Watch a figure on the Monitor page first."
NO_DATA = "No watched figure has data for this week."


class Refused(ValueError):
    """str(e) is written for the user."""


@dataclass(frozen=True)
class Gathered:
    facts: dict
    metric_versions: list
    sources: list


def _watched(space) -> list[kpi_rows.Kpi]:
    """One for each metric: the weekly one if there is one, because its target is for a week."""
    found: dict = {}
    for k in kpi_rows.list_all(space):
        if k.metric_id not in found or k.period == periods.WEEK:
            found[k.metric_id] = k
    return list(found.values())


def _whole(feed: Optional[feeds.Feed], week: date) -> bool:
    return bool(feed and feed.current and feed.current.complete_to >= week + timedelta(days=6))


def missing(space, week: date) -> list[dict]:
    wanted = {k.feed_id for k in _watched(space)}
    return [{"feed": f.name, "completeTo": f.current.complete_to.isoformat() if f.current else None} for f in feeds.list_all(space) if f.id in wanted and not _whole(f, week)]


def gather(space, week: date, still: Callable[[], bool] = lambda: True) -> Gathered:
    watched = _watched(space)
    if not watched:
        raise Refused(NOTHING_WATCHED)
    tables = {f.id: f for f in feeds.list_all(space)}
    metrics = {m.id: m for m in metric_rows.list_all(space)}
    figures, used, versions, series, cleaning = [], {}, [], {}, []
    for k in watched:
        metric, feed = metrics.get(k.metric_id), tables.get(k.feed_id)
        if metric is None or not _whole(feed, week) or not still():
            continue
        catalogue.compute(space, feed, [metric], still=still)
        found = catalogue.kept(space, feed, metric, periods.WEEK)
        if found is None:
            raise Refused("The data changed while the brief was made. It is made again when the new values are there.")
        if feed.id not in used:
            cleaning += notices.of_feed(space, feed)
        used[feed.id] = brief_rows.Source(feed.id, feed.current.dataset_id, feed.current.version_id, feed.current.complete_to)
        versions.append(metric.version_id)
        series[str(metric.id)] = (feed, metric)
        figures.append(_figure(k, metric, feed, found, week))
    if not figures:
        raise Refused(NO_DATA)
    figures.sort(key=lambda f: -abs(f["percent"] or 0.0))
    remarks = [{"metric": f["name"], "text": f["problem"]} for f in figures if f["problem"]]
    for f in [f for f in figures if f["percent"]][:LOOKED_INTO]:
        if not still():
            break
        try:
            where = why.where(space, *series[f["metric"]], periods.WEEK, week)
        except why.Refused:
            continue
        remarks += [{"metric": f["name"], "text": d["text"]} for d in where["data"]]
        f["where"] = next((s["sentence"] for s in where["splits"] if "withheld" not in s and s.get("addsUp")), None)
    end = week + timedelta(days=6)
    alerts = [{"sentence": words.sentence(a.kind, a.period_start, a.facts), "start": a.period_start.isoformat()} for a in kpi_rows.alerts(space, kpi_rows.OPEN) if a.period_start <= end]
    facts = {"week": week.isoformat(), "name": periods.name(week, periods.WEEK), "figures": figures, "alerts": alerts[:MOST_ALERTS], "moreAlerts": max(0, len(alerts) - MOST_ALERTS), "remarks": remarks,
             "leftOut": missing(space, week), "note": why.NOTE, "cleaning": cleaning}
    return Gathered(facts, versions, list(used.values()))


def _figure(k: kpi_rows.Kpi, metric: metric_rows.Metric, feed: feeds.Feed, found: catalogue.Series, week: date) -> dict:
    values = [v for v in found.values if v.start <= week]
    now = next((v.value for v in values if v.start == week), None)
    before = next((v.value for v in values if v.start == periods.step(week, periods.WEEK, -1)), None)
    unit = metric.definition.get("unit", "")
    target = k.target if k.period == periods.WEEK else None
    ahead = {} if found.problem or not values or values[-1].start != week else why.outlook(catalogue.Series(values, found.complete_to), metric, periods.WEEK)
    return {"metric": str(metric.id), "name": metric.name, "feed": feed.name, "unit": unit, "better": metric.definition.get("better", "neither"), "value": now, "before": before, "problem": found.problem,
            "percent": None if now is None or before is None else rules.percent(before, now), "target": target, "where": None,
            "sentence": "" if found.problem else words.changed(metric.name, before, now, unit, periods.step(week, periods.WEEK, -1), week, periods.WEEK) if before is not None and now is not None
            else f"{metric.name} was {words.figure(now, unit)} {words.when(week, periods.WEEK)}." if now is not None else f"{metric.name} has no value {words.when(week, periods.WEEK)}.",
            "againstTarget": words.against(now, target, unit), "expected": ahead["steps"][0] | {"sentence": ahead["sentence"]} if ahead.get("steps") else None, "noForecast": ahead.get("why", "")}
