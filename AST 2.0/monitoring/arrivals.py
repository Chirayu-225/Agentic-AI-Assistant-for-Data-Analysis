"""
arrivals.py - a file arrives for a regular table: does it become the current one, or is it held?

    offer(space, dataset)                                  what the page needs to ask "Is this newer data for Sales?"
    begin(space, name, date column, dataset, complete to)  a new regular table with its first file
    arrive(space, feed, dataset, complete to, accepted)    a file for one that is there: an Outcome

HELD, and the file before stays current, when
    missing, type     a column that is used is not there, or holds something else. Cannot be accepted
    cleaned           the current file was cleaned in the app and this one was not: a scale fix would look like a jump of 1000 times
    older             it ends before the current one
    starts_later      it begins after the current one: a new file replaces the old one, so what came before would be gone
The last three are used after somebody has said so ("use it as it is").
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional

import pandas as pd

from metrics import source
from metrics.definition import Unusable, kind
from metrics.periods import words
from security import sending
from security.private_columns import names_hash, private_columns
from storage import datasets, feeds, given_outside, policy, versions

MAY_ACCEPT = ("cleaned", "older", "starts_later")
_KIND = {"num": "numbers", "str": "text", "bool": "yes and no", "datetime": "dates", "other": "values of different kinds"}
_TRIES = 5


class Refused(ValueError):
    """str(e) is written for the user."""


@dataclass(frozen=True)
class Outcome:
    state: str
    reasons: list = field(default_factory=list)


@dataclass(frozen=True)
class Facts:
    first: date
    last: date
    cleaned: bool


def date_columns(table: pd.DataFrame) -> list[tuple[str, date, date]]:
    out = []
    for column in dict.fromkeys(map(str, table.columns)):
        try:
            if kind(table, column) == "datetime" and table[column].notna().any():
                out.append((column, table[column].min().date(), table[column].max().date()))
        except Unusable:            # two columns of this name
            continue
    return out


def offer(space, dataset: datasets.Dataset) -> dict:
    table = source.read(space, dataset)
    dates = date_columns(table)
    with_dates = {c for c, _, _ in dates}
    return {"datasetId": str(dataset.id), "dates": [{"column": c, "first": a.isoformat(), "last": b.isoformat()} for c, a, b in dates],
            "feeds": [{"id": str(f.id), "name": f.name, "dateColumn": f.date_column, "isCurrent": f.current is not None and f.current.dataset_id == dataset.id,
                       "fits": f.date_column in with_dates and all(c in table.columns for c in feeds.needed_columns(space, f.id))} for f in feeds.list_all(space)]}


def _facts(table: pd.DataFrame, column: str, dataset: datasets.Dataset) -> Facts:
    days = table[column].dropna()
    return Facts(days.min().date(), days.max().date(), dataset.version is not None and not dataset.version.is_original)


def _checked_day(complete_to: date, first: date) -> date:
    if complete_to > datetime.now(timezone.utc).date() + timedelta(days=1):         # it may be tomorrow already where the user is
        raise Refused("The data cannot be complete up to a day in the future.")
    if complete_to < first:
        raise Refused(f"The first date in this file is {words(first)}. Choose that day or a later one.")
    return complete_to


NOT_KNOWN = "(an earlier version that could not be read)"       # counts as a private column, in doubt


def _about_people(space, dataset: datasets.Dataset, table: pd.DataFrame) -> dict:
    """What feeds.put() remembers for the files after this one: the columns that are private in it, in any of its versions."""
    marks = policy.column_rules(space, [dataset.id]).get(str(dataset.id), {})
    rules = sending.Rules(frozenset(n for n, held in marks.items() if held), frozenset(n for n, held in marks.items() if not held))
    found = set()
    with sending.rules(rules):
        found |= set(map(sending.key, private_columns(table)))
        for v in versions.history(space, dataset.id):
            if dataset.version is not None and v.id == dataset.version.id:
                continue
            try:
                found |= set(map(sending.key, private_columns(source.read(space, replace(dataset, version=v)))))
            except Exception as e:  # noqa: BLE001 - whatever keeps it from being read
                print(f"[monitoring] an earlier version could not be looked at: {type(e).__name__}", flush=True)
                found.add(NOT_KNOWN)
    return {"found": sorted(found), "columns": sorted(set(map(sending.key, table.columns)))}


def _looked(space, dataset: datasets.Dataset, people: dict) -> None:
    """So that it need not be read again for an AI program outside of the app."""
    if NOT_KNOWN not in people["found"]:
        given_outside.looked(space, dataset, map(names_hash, people["found"]))


def _misfits(table: pd.DataFrame, needed: dict[str, str]) -> list[dict]:
    out = []
    for column, wanted in needed.items():
        try:
            found = kind(table, column)
        except Unusable:
            out.append({"code": "missing", "column": column})
            continue
        if found != wanted:
            out.append({"code": "type", "column": column, "found": found, "wanted": wanted})
    return out


def reason_words(reason: dict) -> str:
    column = reason.get("column")
    return {"missing": f"The column {column} is missing, or is there twice.",
            "type": f"The column {column} holds {_KIND.get(reason.get('found'), 'something else')} now, and held {_KIND.get(reason.get('wanted'), 'something else')} before.",
            "cleaned": "The file before was cleaned in the app, and this one was not. Clean it in the same way first, or use it as it is.",
            "older": f"It ends on {reason.get('new')}, and the file before on {reason.get('old')}.",
            "starts_later": f"It begins on {reason.get('new')}, and the file before on {reason.get('old')}. A new file replaces the one before, so the time before {reason.get('new')} would be gone.",
            }.get(reason.get("code"), "It does not fit.")


def begin(space, name: str, date_column: str, dataset: datasets.Dataset, complete_to: date) -> feeds.Feed:
    table = source.read(space, dataset)
    known = {c: first for c, first, _ in date_columns(table)}
    if date_column not in known:
        raise Refused("Choose a column with dates. Without one, nothing can be said about weeks or months.")
    day = _checked_day(complete_to, known[date_column])
    versions.record_original(space, dataset.id)             # values are kept for a version, so there has to be one
    people = _about_people(space, dataset, table)
    made = feeds.make(space, name, date_column)
    if not feeds.put(space, made, dataset.id, feeds.CURRENT, day, [], None, **people):
        raise Refused("The regular table was changed meanwhile. Reload the page.")
    _looked(space, dataset, people)
    return feeds.get(space, made)


def arrive(space, feed_id, dataset: datasets.Dataset, complete_to: date, accepted: Iterable[str] = ()) -> Optional[Outcome]:
    """None: no such regular table."""
    table = source.read(space, dataset)
    versions.record_original(space, dataset.id)
    people = _about_people(space, dataset, table)
    for _ in range(_TRIES):
        feed = feeds.get(space, feed_id)
        if feed is None:
            return None
        before = feed.current
        if before is not None and before.dataset_id == dataset.id and before.complete_to == complete_to:
            return Outcome(feeds.CURRENT)               # the same file again
        reasons = _misfits(table, {feed.date_column: "datetime", **feeds.needed_columns(space, feed.id)})
        if not any(r["column"] == feed.date_column for r in reasons):
            if not table[feed.date_column].notna().any():
                raise Refused(f"The column {feed.date_column} has no dates in this file.")
            facts = _facts(table, feed.date_column, dataset)
            _checked_day(complete_to, facts.first)
            if before is not None and before.dataset_id != dataset.id:
                reasons += _against(space, before, facts, complete_to, feed.date_column)
        left = [r for r in reasons if r["code"] not in MAY_ACCEPT or r["code"] not in set(accepted)]
        state = feeds.HELD if left else feeds.CURRENT
        if state == feeds.HELD and before is not None and before.dataset_id == dataset.id:
            raise Refused(" ".join(map(reason_words, left)))        # it cannot hold itself: it stays as it is
        if feeds.put(space, feed.id, dataset.id, state, complete_to, left, (before.dataset_id, before.version_id) if before else None, **people):
            _looked(space, dataset, people)
            return Outcome(state, left)
    raise Refused("Several files arrived at the same moment. Try again.")


def _against(space, before: feeds.File, new: Facts, complete_to: date, column: str) -> list[dict]:
    old_dataset, out = datasets.get(space, str(before.dataset_id)), []
    if old_dataset is None:
        return out
    if old_dataset.version is not None and not old_dataset.version.is_original and not new.cleaned:
        out.append({"code": "cleaned"})
    if complete_to < before.complete_to:
        out.append({"code": "older", "new": words(complete_to), "old": words(before.complete_to)})
    try:
        days = source.read(space, old_dataset)[column].dropna()
        first = days.min().date() if len(days) else None
    except Exception as e:  # noqa: BLE001 - the old file cannot be read any more: a newer one is all the more welcome
        print(f"[monitoring] the file before could not be compared: {type(e).__name__}", flush=True)
        return out
    if first is not None and new.first > first:
        out.append({"code": "starts_later", "new": words(new.first), "old": words(first)})
    return out
