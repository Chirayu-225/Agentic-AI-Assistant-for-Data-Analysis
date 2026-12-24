"""
notices.py - what is still open in the cleaning of the data behind a metric (data_cleaning/notice.py).

    of_feed(space, feed, definition)             for the page: a list of notices with the name of the table, also that newer data waits
    of_dataset(space, dataset id, name, definition)   the same for a file that may not be the current one any more
    why_no_dates(space, dataset, date column)    a waiting question about the dates stops every value over time: the sentence, or ""

Looked up each time a figure is shown, and never kept with a value: a point can be settled a minute later.
"""
from __future__ import annotations

from typing import Optional

from data_cleaning import notice
from storage import datasets, feeds


def columns_of(definition: Optional[dict]) -> Optional[set]:
    if not definition:
        return None
    parts = [definition.get("calculation"), definition.get("dividedBy"), *definition.get("filters", ())]
    return {p["column"] for p in parts if p and p.get("column")} | {definition["date"], *definition.get("splits", ())}


def of_dataset(space, dataset_id, name: str, definition: Optional[dict] = None) -> list[dict]:
    found = notice.of_id(space, dataset_id)
    said = found and found.about(columns_of(definition))
    return [{"name": name, **said}] if said else []


def of_feed(space, feed: Optional[feeds.Feed], definition: Optional[dict] = None) -> list[dict]:
    if feed is None or feed.current is None:
        return []
    out = of_dataset(space, feed.current.dataset_id, feed.name, definition)
    if feed.held:                                       # said in grey: the figure is right for the file it is made from
        last = max(f.complete_to for f in feed.held)
        out.append({"name": feed.name, **notice.plain(f"Newer data up to {last.day} {last:%B} waits for the person who added it. This uses the file before.")})
    return out


def why_no_dates(space, dataset: datasets.Dataset, column: str) -> str:
    found = notice.of(space, dataset)
    if found.unknown:
        return f"It could not be looked up whether a question about the dates in {column} is open. Until then nothing is computed over time."
    if not found.date_waits(column):
        return ""
    return f"The dates in {column} can be read in two ways, and nobody has said which one is right. Until then nothing is computed over time."
