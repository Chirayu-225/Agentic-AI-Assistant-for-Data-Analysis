"""
bi_routes.py - the addresses of metrics, monitoring, dashboards, briefs and memory (docs/design/phase-2.md). api.py adds them to the app
with add(), and hands in what every route there uses: who may look (Reads), who may change (Changes), the limits and the last catch.

No `from __future__ import annotations` here: FastAPI has to see Reads and Changes themselves, not their names.
"""
from datetime import date
from types import SimpleNamespace
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field

from agents import metric_specialist
from audit import audit_log
from erasure import goes_with
from jobs import dataset as dataset_work
from jobs import privacy
from llm.resilience import UserFacingError
from metrics import catalogue, definition, periods, source, values
from monitoring import arrivals
from storage import datasets, feeds, metric_rows

NO_SUCH_FEED = {"success": False, "error": "This regular table is not available. Reload the page to see your list."}
NO_SUCH_METRIC = {"success": False, "error": "This metric is not available. Reload the page to see your list."}
NO_SUCH_FILE = {"success": False, "error": "This dataset is not available. Reload the page to see your list."}
IN_PATH = "feeds|metrics"                       # the first parts of these addresses, for the log, which leaves the ids out
SAID = (UserFacingError, metric_specialist.Refused, feeds.Refused, arrivals.Refused, catalogue.Refused, source.NotReadable, definition.Unusable)        # their text is written for the user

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


class Previewed(BaseModel):
    feedId: Id
    definition: dict
    period: Literal["day", "week", "month"] = "week"


class MetricWords(BaseModel):
    feedId: Id
    text: Annotated[str, Field(max_length=metric_specialist.MOST_TEXT)]


class FeedRef(BaseModel):
    feedId: Id


class NewMetric(BaseModel):
    feedId: Id
    name: Annotated[str, Field(max_length=200)]
    description: Annotated[str, Field(max_length=1000)] = ""
    definition: dict


class MetricChange(BaseModel):
    version: int                                        # the one the page showed
    name: Annotated[str, Field(max_length=200)]
    description: Annotated[str, Field(max_length=1000)] = ""
    definition: Optional[dict] = None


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


def _metric(m: metric_rows.Metric) -> dict:
    return {"id": str(m.id), "feedId": str(m.feed_id), "name": m.name, "description": m.description, "version": m.version_no, "changedAt": m.changed_at.isoformat(timespec="seconds"),
            "definition": m.definition, "sentence": definition.sentence(definition.read(m.definition)), "unit": m.definition.get("unit", ""), "better": m.definition.get("better", "neither")}


def _series(s: catalogue.Series, period: str) -> dict:
    return {"period": period, "completeTo": s.complete_to.isoformat(), "withoutDate": s.without_date, "openRows": s.open_rows, "problem": s.problem,
            "values": [{"start": v.start.isoformat(), "name": periods.name(v.start, period), "value": v.value, "rows": v.rows} for v in s.values]}


def _last(s: Optional[catalogue.Series], period: str) -> Optional[dict]:
    """For a list: the last two periods. None: nothing was computed for this file yet."""
    return s and _series(catalogue.Series(s.values[-2:], s.complete_to, s.without_date, s.open_rows, s.problem), period)


def _written(w: metric_specialist.Written) -> dict:
    note = " ".join(f"No row has “{value}” in {column}: check the spelling." for column, value in w.unknown[:3])
    return {"name": w.name, "definition": w.definition.to_dict(), "sentence": definition.sentence(w.definition), "note": note}


def add(app, tools: SimpleNamespace) -> None:
    Reads, Changes, limit = tools.Reads, tools.Changes, tools.limit

    def answer(work) -> dict:
        def said():
            try:
                return work()
            except SAID as e:
                return {"success": False, "error": str(e)}
            except values.NotVerified:
                return {"success": False, "error": catalogue.NOT_VERIFIED}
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
            if done.state == feeds.CURRENT:
                catalogue.compute(space, feeds.get(space, feed_id), metric_rows.list_all(space, feeds.as_id(feed_id)))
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

    @app.get("/feeds/{feed_id}/columns")
    def feed_columns(feed_id: str, space: Reads):
        """What a metric can be made of."""
        limit("medium", f"{space.person}:metrics")

        def work():
            found = feeds.get(space, feed_id)
            return {"success": True, "columns": catalogue.columns(space, found)} if found else NO_SUCH_FEED
        return answer(work)

    # ── metrics ──────────────────────────────────────────────────────────────
    @app.get("/metrics")
    def list_metrics(space: Reads):
        def work():
            tables = {f.id: f for f in feeds.list_all(space)}
            return {"success": True, "metrics": [{**_metric(m), "feed": tables[m.feed_id].name, "last": _last(catalogue.kept(space, tables[m.feed_id], m, periods.WEEK), periods.WEEK)}
                                                 for m in metric_rows.list_all(space) if m.feed_id in tables]}
        return answer(work)

    @app.post("/metrics/preview")
    def preview_metric(req: Previewed, space: Changes):
        limit("medium", f"{space.person}:metrics")

        def work():
            found = feeds.get(space, req.feedId)
            if found is None:
                return NO_SUCH_FEED
            said, values_now = catalogue.preview(space, found, req.definition, req.period)
            return {"success": True, "sentence": said, "last": _last(values_now, req.period)}
        return answer(work)

    def with_ai(space, feed_id: str, work) -> dict:
        """A step about the current file of a regular table that may ask the AI, under the privacy rules for that file."""
        limit("medium", space.person)

        def asked():
            found = feeds.get(space, feed_id)
            if found is None:
                return NO_SUCH_FEED
            d, _ = catalogue.current(space, found)
            about(d)
            with privacy.about(space, [dataset_work.Open(space, d.url, d.name, d)]):
                return {"success": True, **work(found)}
        return answer(asked)

    @app.post("/metrics/from-words")
    def metric_from_words(req: MetricWords, space: Changes):
        """Words to a definition, for the form. Nothing is saved."""
        return with_ai(space, req.feedId, lambda feed: {"written": _written(metric_specialist.from_words(space, feed, req.text))})

    @app.post("/metrics/suggestions")
    def suggest_metrics(req: FeedRef, space: Changes):
        def work(feed):
            taken = [m.name for m in metric_rows.list_all(space, feed.id)]
            return {"suggestions": [_written(w) for w in metric_specialist.suggest(space, feed, taken)]}
        return with_ai(space, req.feedId, work)

    @app.post("/metrics")
    def make_metric(req: NewMetric, space: Changes):
        limit("medium", f"{space.person}:metrics")

        def work():
            found = feeds.get(space, req.feedId)
            made = found and catalogue.make(space, found, req.name, req.description, req.definition)
            if not made:
                return NO_SUCH_FEED
            audit_log.record("metric_made")
            return {"success": True, "metric": _metric(made)}
        return answer(work)

    @app.get("/metrics/{metric_id}")
    def one_metric(metric_id: str, space: Reads, period: Literal["day", "week", "month"] = "week"):
        limit("medium", f"{space.person}:metrics")

        def work():
            m = metric_rows.get(space, metric_id)
            found = m and feeds.get(space, m.feed_id)
            if not found:
                return NO_SUCH_METRIC
            shown = catalogue.series(space, found, m, period)
            return {"success": True, "metric": {**_metric(m), "feed": found.name}, "series": _series(shown, period),
                    "versions": [{"version": n, "sentence": definition.sentence(definition.read(d)), "at": at.isoformat(timespec="seconds")} for n, d, at in metric_rows.versions_of(space, m.id)]}
        return answer(work)

    @app.patch("/metrics/{metric_id}")
    def change_metric(metric_id: str, req: MetricChange, space: Changes):
        limit("medium", f"{space.person}:metrics")

        def work():
            m = metric_rows.get(space, metric_id)
            found = m and feeds.get(space, m.feed_id)
            after = found and catalogue.change(space, found, m, req.version, req.name, req.description, req.definition)
            if not after:
                return NO_SUCH_METRIC
            audit_log.record("metric_changed", version=after.version_no)
            return {"success": True, "metric": _metric(after)}
        return answer(work)

    @app.get("/metrics/{metric_id}/deletion")
    def metric_deletion(metric_id: str, space: Changes):
        return answer(lambda: tools.goes_with(goes_with.metric(space, metric_id), NO_SUCH_METRIC))

    @app.delete("/metrics/{metric_id}")
    def delete_metric(metric_id: str, space: Changes):
        def work():
            return goes_with.metric(space, metric_id) is not None and metric_rows.erase(space, feeds.as_id(metric_id))
        return deleted(space, "metric_deleted", NO_SUCH_METRIC, work)
