"""
bi_routes.py - the addresses of metrics, monitoring, dashboards, briefs and memory (docs/design/phase-2.md). api.py adds them to the app
with add(), and hands in what every route there uses: who may look (Reads), who may change (Changes), the limits and the last catch.

No `from __future__ import annotations` here: FastAPI has to see Reads and Changes themselves, not their names.
"""
from datetime import date
from types import SimpleNamespace
from typing import Annotated, Optional

from pydantic import BaseModel, Field

from audit import audit_log
from erasure import goes_with
from metrics import definition, source, values
from monitoring import arrivals
from storage import datasets, feeds

NO_SUCH_FEED = {"success": False, "error": "This regular table is not available. Reload the page to see your list."}
NO_SUCH_FILE = {"success": False, "error": "This dataset is not available. Reload the page to see your list."}
IN_PATH = "feeds"                       # the first parts of these addresses, for the log, which leaves the ids out
SAID = (feeds.Refused, arrivals.Refused, source.NotReadable, definition.Unusable)        # their text is written for the user
NOT_VERIFIED = "Two ways of computing this did not agree, so no figure is shown."

Id = Annotated[str, Field(max_length=64)]


class FileRef(BaseModel):
    fileUrl: Annotated[str, Field(max_length=200)]
    filename: Annotated[str, Field(max_length=1000)]


class NewFeed(BaseModel):
    name: Annotated[str, Field(max_length=200)]
    datasetId: Id
    dateColumn: Annotated[str, Field(max_length=500)]
    completeTo: date


class NewerData(BaseModel):
    datasetId: Id
    completeTo: date
    accept: Annotated[list[Annotated[str, Field(max_length=20)]], Field(max_length=5)] = []


class FeedChange(BaseModel):
    name: Optional[Annotated[str, Field(max_length=200)]] = None
    expectedEvery: Optional[Annotated[int, Field(ge=0, le=400)]] = None          # 0: newer data is never late


class HeldFile(BaseModel):
    datasetId: Id


def _file(f: feeds.File) -> dict:
    return {"datasetId": str(f.dataset_id), "name": f.dataset_name, "completeTo": f.complete_to.isoformat(), "addedAt": f.added_at.isoformat(timespec="seconds"),
            **({"reasons": reasons(f.reasons)} if f.state == feeds.HELD else {})}


def reasons(found: list) -> list[dict]:
    return [{"code": r.get("code"), "text": arrivals.reason_words(r), "mayAccept": r.get("code") in arrivals.MAY_ACCEPT} for r in found]


def _feed(f: feeds.Feed) -> dict:
    return {"id": str(f.id), "name": f.name, "dateColumn": f.date_column, "expectedEvery": f.expected_every, "current": _file(f.current) if f.current else None,
            "held": [_file(x) for x in f.held], "earlier": sum(x.state == feeds.REPLACED for x in f.files)}


def add(app, tools: SimpleNamespace) -> None:
    Reads, Changes, limit = tools.Reads, tools.Changes, tools.limit

    def answer(work) -> dict:
        def said():
            try:
                return work()
            except SAID as e:
                return {"success": False, "error": str(e)}
            except values.NotVerified:
                return {"success": False, "error": NOT_VERIFIED}
        return tools.route(said)

    def deleted(space, event: str, none: dict, work) -> dict:
        return answer(lambda: tools.deleted(space, event, none, work))

    def about(dataset: datasets.Dataset) -> None:
        audit_log.bind(dataset_id=str(dataset.id), filename=dataset.name[:80])

    # ── regular tables ───────────────────────────────────────────────────────
    @app.get("/feeds")
    def list_feeds(space: Reads):
        return answer(lambda: {"success": True, "feeds": [_feed(f) for f in feeds.list_all(space)]})

    @app.post("/feeds/offer")
    def offer_file(req: FileRef, space: Changes):
        """For the page of a file: its columns with dates, and the regular tables it could be newer data for."""
        limit("medium", f"{space.person}:feeds", req.filename)

        def work():
            d = datasets.find(space, req.fileUrl, req.filename)
            if d is None:
                return NO_SUCH_FILE
            about(d)
            return {"success": True, **arrivals.offer(space, d)}
        return answer(work)

    @app.post("/feeds")
    def make_feed(req: NewFeed, space: Changes):
        limit("medium", f"{space.person}:feeds")

        def work():
            d = datasets.get(space, req.datasetId)
            if d is None:
                return NO_SUCH_FILE
            about(d)
            made = arrivals.begin(space, req.name, req.dateColumn, d, req.completeTo)
            audit_log.record("feed_made")
            return {"success": True, "feed": _feed(made)}
        return answer(work)

    @app.post("/feeds/{feed_id}/files")
    def newer_data(feed_id: str, req: NewerData, space: Changes):
        limit("medium", f"{space.person}:feeds")

        def work():
            d = datasets.get(space, req.datasetId)
            if d is None:
                return NO_SUCH_FILE
            about(d)
            done = arrivals.arrive(space, feed_id, d, req.completeTo, req.accept)
            if done is None:
                return NO_SUCH_FEED
            audit_log.record("feed_data", kind=done.state)
            return {"success": True, "state": done.state, "reasons": reasons(done.reasons), "feed": _feed(feeds.get(space, feed_id))}
        return answer(work)

    @app.post("/feeds/{feed_id}/leave-out")
    def leave_file_out(feed_id: str, req: HeldFile, space: Changes):
        def work():
            feed, file = feeds.as_id(feed_id), feeds.as_id(req.datasetId)
            return {"success": True} if feed and file and feeds.leave_out(space, feed, file) else NO_SUCH_FEED
        return answer(work)

    @app.get("/feeds/{feed_id}")
    def one_feed(feed_id: str, space: Reads):
        def work():
            found = feeds.get(space, feed_id)
            return {"success": True, "feed": _feed(found)} if found else NO_SUCH_FEED
        return answer(work)

    @app.patch("/feeds/{feed_id}")
    def change_feed(feed_id: str, req: FeedChange, space: Changes):
        def work():
            wanted = feeds.as_id(feed_id)
            if wanted is None or not feeds.change(space, wanted, req.name, req.expectedEvery or None, clear=req.expectedEvery == 0):
                return NO_SUCH_FEED
            audit_log.record("feed_changed")
            return {"success": True, "feed": _feed(feeds.get(space, wanted))}
        return answer(work)

    @app.get("/feeds/{feed_id}/deletion")
    def feed_deletion(feed_id: str, space: Changes):
        return answer(lambda: tools.goes_with(goes_with.feed(space, feed_id), NO_SUCH_FEED))

    @app.delete("/feeds/{feed_id}")
    def delete_feed(feed_id: str, space: Changes):
        """The regular table with what was defined on it. Its datasets stay."""
        def work():
            return goes_with.feed(space, feed_id) is not None and feeds.erase(space, feeds.as_id(feed_id))
        return deleted(space, "feed_deleted", NO_SUCH_FEED, work)
