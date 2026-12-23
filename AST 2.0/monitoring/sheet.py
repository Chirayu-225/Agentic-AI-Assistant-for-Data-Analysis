"""
sheet.py - the shared sheet of a regular table, read once a day (jobs/fetch_job.py). Uses the import of the app as it is: only Google's
addresses, the size limit of uploads, and no page that asks for a sign-in.

    checked(link)                                 the link as it is kept, or Refused
    fetch(space, feed_id, link, zone, still)      an Outcome: new, same, held or failed, and a sentence

THE LINK opens the file for anybody who has it. It is in one column of one table, and in no log, no job, no alert and no answer of the app.

COMPLETE UP TO: nobody is there to confirm it, so today is left out, because it may not be over in the sheet. The last date in the file
counts when it is earlier.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from ingestion import data_connectors
from metrics import source
from metrics.definition import Unusable, kind
from monitoring import arrivals, rules
from storage import datasets, feeds, kpi_rows

NEW, SAME, HELD, FAILED = "new", "same", "held", "failed"


class Refused(ValueError):
    """str(e) is written for the user."""


@dataclass(frozen=True)
class Outcome:
    state: str
    said: str = ""


def checked(link: str) -> str:
    try:
        what, file_id, gid = data_connectors.parse_drive_link(str(link or "").strip())
    except data_connectors.ConnectorError as e:
        raise Refused(str(e)) from None
    if what == "sheet":
        return f"https://docs.google.com/spreadsheets/d/{file_id}/edit" + (f"#gid={gid}" if gid else "")
    return f"https://drive.google.com/file/d/{file_id}/view"


def today_in(zone: str) -> date:
    try:
        return datetime.now(ZoneInfo(zone)).date()
    except Exception:  # noqa: BLE001 - Windows without the list of time zones: the time of this computer
        return datetime.now(timezone.utc).astimezone().date()


def fetch(space, feed_id, link: str, zone: str, still: Callable[[], bool] = lambda: True) -> Outcome:
    try:
        data, name = data_connectors.fetch_drive(link)
    except data_connectors.ConnectorError as e:
        return Outcome(FAILED, str(e))
    feed = feeds.get(space, feed_id)
    if feed is None or not still():
        return Outcome(FAILED, "The regular table was changed meanwhile.")
    try:
        done = data_connectors.store(data, name, space, "drive")
    except data_connectors.ConnectorError as e:
        return Outcome(FAILED, str(e))
    dataset = datasets.find(space, done["url"], name)
    if dataset is None:
        return Outcome(FAILED, "The file could not be read.")
    before = feed.current
    if any(f.dataset_id == dataset.id for f in feed.held):
        return Outcome(HELD, "The sheet has not changed, and is still held.")
    try:
        day = _complete_to(space, feed, dataset, today_in(zone))
        if before is not None and before.dataset_id == dataset.id and (day is None or day <= before.complete_to):
            return Outcome(SAME, "The sheet has not changed.")
        out = arrivals.arrive(space, feed.id, dataset, day or today_in(zone))           # without dates it is held, whatever the day
    except (arrivals.Refused, source.NotReadable) as e:
        return Outcome(FAILED, str(e))
    if out is None:
        return Outcome(FAILED, "The regular table was changed meanwhile.")
    if out.state == feeds.CURRENT:
        return Outcome(NEW, "")
    why = " ".join(map(arrivals.reason_words, out.reasons))
    _alert(space, feed, dataset.id, today_in(zone), why)
    return Outcome(HELD, why[:400])


def _complete_to(space, feed: feeds.Feed, dataset: datasets.Dataset, today: date) -> date | None:
    """None: the date column is not there, or holds no dates."""
    table = source.read(space, dataset)
    try:
        if kind(table, feed.date_column) != "datetime" or not table[feed.date_column].notna().any():
            return None
    except Unusable:
        return None
    last = table[feed.date_column].max().date()
    confirmed = feed.current.complete_to if feed.current else date.min           # what a person has said already still holds
    return min(last, max(today - timedelta(days=1), confirmed))


def _alert(space, feed: feeds.Feed, dataset_id, today: date, why: str) -> None:
    """One at a time: while it is open, another held file adds none."""
    rule = kpi_rows.rule_of_feed(space, feed.id, rules.BROKEN)
    if not any(a.rule_id == rule for a in kpi_rows.alerts(space, "open")):
        kpi_rows.note_alert(space, rule, dataset_id, today, {"feed": feed.name, "problems": [{"text": f"The daily sheet of {feed.name} is held, and the file before is still used. {why}"[:900]}]})
