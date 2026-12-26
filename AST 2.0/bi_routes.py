"""
bi_routes.py - the addresses of metrics, monitoring, dashboards, briefs and memory (docs/design/phase-2.md). api.py adds them to the app
with add(), and hands in what every route there uses: who may look (Reads), who may change (Changes), the limits and the last catch.

No `from __future__ import annotations` here: FastAPI has to see Reads and Changes themselves, not their names.
"""
import json
import uuid
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field

from agents import investigation, metric_specialist, writer
from audit import audit_log
from briefs import facts as brief_facts, text as brief_text
from erasure import goes_with
from jobs import brief_job, investigation_job
from jobs import dataset as dataset_work
from jobs import privacy
from llm.resilience import UserFacingError
from metrics import catalogue, definition, notices, periods, remembered, source, values
from monitoring import arrivals, rules, sheet, why, words
from auth import workspaces
from data_cleaning import notice
from storage import brief_rows, checks, dashboards, datasets, feeds, job_queue, kpi_rows, memory_rows, metric_rows, policy, recipes, saved, schedules

NO_SUCH_FEED = {"success": False, "error": "This regular table is not available. Reload the page to see your list."}
NO_SUCH_METRIC = {"success": False, "error": "This metric is not available. Reload the page to see your list."}
NO_SUCH_ENTRY = {"success": False, "error": "This entry is not available. Reload the page to see your list."}
NO_SUCH_BRIEF = {"success": False, "error": "This brief is not available. Reload the page."}
NO_SUCH_DASHBOARD = {"success": False, "error": "This dashboard is not available. Reload the page."}
NO_SUCH_SCHEDULE = {"success": False, "error": "This is not available. Reload the page."}
NO_SUCH_KPI = {"success": False, "error": "This figure is not watched any more. Reload the page to see your list."}
NO_SUCH_ALERT = {"success": False, "error": "This alert is not available. Reload the page to see your list."}
NO_SUCH_FILE = {"success": False, "error": "This dataset is not available. Reload the page to see your list."}
IN_PATH = "feeds|metrics|kpis|alerts|schedules|dashboards|briefs|memory"                       # the first parts of these addresses, for the log, which leaves the ids out
SAID = (investigation.Refused, remembered.Refused, brief_facts.Refused, brief_text.Refused, why.Refused, sheet.Refused, job_queue.TooMany, UserFacingError, rules.Refused, metric_specialist.Refused, feeds.Refused, arrivals.Refused, catalogue.Refused, source.NotReadable, definition.Unusable)        # their text is written for the user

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


class RuleSettings(BaseModel):
    kind: Literal["limit", "change", "unusual"]
    settings: dict = {}
    enabled: bool = True


class NewKpi(BaseModel):
    metricId: Id
    period: Literal["day", "week", "month"] = "week"
    target: Optional[float] = None
    rules: Annotated[list[RuleSettings], Field(max_length=3)] = []


class KpiChange(BaseModel):
    target: Optional[float] = None
    rules: Annotated[list[RuleSettings], Field(max_length=3)] = []


class AlertChange(BaseModel):
    state: Literal["open", "seen", "closed"]
    note: Annotated[str, Field(max_length=500)] = ""


class DailySheet(BaseModel):
    link: Annotated[Optional[str], Field(max_length=500)] = None          # None: the one that is there
    time: Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")] = "06:00"
    timeZone: Annotated[str, Field(max_length=60)] = schedules.ZONE
    enabled: bool = True


class Investigated(BaseModel):
    question: Annotated[str, Field(max_length=investigation.MOST_TEXT)]


class ToRemember(BaseModel):
    kind: Literal["word", "rule", "note"]
    text: Annotated[str, Field(max_length=1000)] = ""           # the word or the note
    feedId: Optional[Id] = None                                 # of a rule, and of a note that is only for this regular table
    metricId: Optional[Id] = None                               # of a word
    rule: Optional[dict] = None                                 # {"column", "op", "value"}: the rows that are left out


class Switched(BaseModel):
    enabled: bool


class BriefSchedule(BaseModel):
    weekday: Annotated[int, Field(ge=1, le=7)] = 1
    time: Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")] = "08:00"
    timeZone: Annotated[str, Field(max_length=60)] = schedules.ZONE
    enabled: bool = True


class NewBrief(BaseModel):
    without: bool = False                                               # leave out the tables whose data does not hold the whole week


class BriefText(BaseModel):
    seen: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]              # the version the page showed
    lines: Annotated[list[Annotated[str, Field(max_length=5000)]], Field(max_length=200)]


class Explained(BaseModel):
    period: Literal["day", "week", "month"] = "week"
    start: Optional[date] = None
    against: Literal["before", "year"] = "before"


class BriefDecision(BaseModel):
    seen: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    approve: bool


class DashboardName(BaseModel):
    name: Annotated[str, Field(max_length=200)]


class DashboardChange(BaseModel):
    name: Annotated[Optional[str], Field(max_length=200)] = None
    order: Annotated[Optional[list[Id]], Field(max_length=dashboards.MOST_TILES)] = None


class Pinned(BaseModel):
    what: Literal["metric", "answer", "result"]
    id: Id
    period: Literal["day", "week", "month"] = "week"
    forecast: bool = False


class TileRef(BaseModel):
    tileId: Id


class AnswerRef(BaseModel):
    answerId: Id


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


def _schedule(s: schedules.Schedule, names: dict) -> dict:
    return {"id": str(s.id), "kind": s.kind, "feedId": str(s.feed_id) if s.feed_id else None, "weekday": s.weekday, "time": s.at_time.strftime("%H:%M"), "timeZone": s.time_zone, "enabled": s.enabled,
            "nextDue": s.next_due.isoformat(timespec="seconds") if s.next_due else None, "runAs": names.get(str(s.run_as)) if s.run_as else None,
            "stopped": "It switched itself off, because the person who had switched it on is not an owner any more. An owner can switch it on again." if s.stopped else "",
            "hasLink": s.has_link, "lastTry": s.last_try.isoformat(timespec="seconds") if s.last_try else None, "lastState": s.last_state, "lastSaid": s.last_said}


def _brief_row(b: brief_rows.Brief, names: dict) -> dict:
    return {"id": str(b.id), "week": b.week.isoformat(), "name": periods.name(b.week, periods.WEEK), "revision": b.revision, "state": b.state, "madeAt": b.created_at.isoformat(timespec="seconds"),
            "decidedAt": b.decided_at.isoformat(timespec="seconds") if b.decided_at else None, "decidedBy": names.get(str(b.decided_by), workspaces.FORMER) if b.decided_at and names else None}


def _brief(b: brief_rows.Brief, names: dict) -> dict:
    who = lambda no: names.get(str(b.writers.get(no)), workspaces.FORMER) if names else "you"
    lines = [{"text": x["text"], "typedBy": who(x["by"]) if x.get("typed") else None, "changedBy": who(x["by"]) if "by" in x and not x.get("typed") else None, "ai": bool(x.get("ai"))} for x in b.lines]
    return {**_brief_row(b, names), "seen": b.sha256, "facts": b.facts, "lines": lines, "current": b.current, "callsLeft": brief_rows.MOST_CALLS - max(b.calls, 1), "endsAt": (b.created_at + timedelta(days=brief_rows.DAYS)).isoformat(timespec="seconds")}


def _entry(e: memory_rows.Entry, names: dict) -> dict:
    return {"id": str(e.id), "kind": e.kind, "sentence": remembered.words(e.kind, e.content, e.metric_name or ""), "enabled": e.enabled, "feed": e.feed_name, "addedAt": e.created_at.isoformat(timespec="seconds"),
            "addedBy": names.get(str(e.created_by), workspaces.FORMER) if names else None}


DECIDED = {"none": NO_SUCH_BRIEF, "not allowed": NO_SUCH_BRIEF,
           "changed": {"success": False, "error": "Somebody changed the text since you opened it. Read it again, then decide."},
           "decided": {"success": False, "error": "This brief was decided already. Reload the page."},
           "expired": {"success": False, "error": "This draft is older than 14 days, so it has ended. Make a new one."},
           "data": {"success": False, "error": "The data changed since this draft was made, so it was not approved. A new draft is being made: read that one."}}

NO_VALUES = "It is not computed yet for the current data."


def _watched(space) -> dict:
    """The metric of each watched figure."""
    metrics = {m.id: m for m in metric_rows.list_all(space)}
    return {k.id: metrics.get(k.metric_id) for k in kpi_rows.list_all(space)}


def _open_points(space, a: kpi_rows.Alert, watched: dict) -> list[dict]:
    """What is open now in the file that an alert was found in. A file that was held raised none about a figure."""
    metric = watched.get(a.kpi_id)
    if metric is None:
        return []
    found = notices.of_dataset(space, a.dataset_id, a.facts.get("feed", ""), metric.definition)
    out = [{**n, "text": "This may be the data. " + n["text"]} if n["strong"] else n for n in found]
    feed = feeds.get(space, metric.feed_id)
    if feed is not None and feed.current is not None and str(feed.current.dataset_id) == str(a.dataset_id) and recipes.changed(space, feed.id):
        out.append({"name": feed.name, **notice.plain("The cleaning of this regular table was changed after the file before, so a part of this may come from that.", strong=True)})
    return out


def _tile(space, t: dashboards.Tile, tables: dict, all_metrics: dict) -> dict:
    """A figure of the current data, or a picture of the day it was asked. What cannot be shown says why, and never shows an older figure."""
    base = {"id": str(t.id), "what": t.what, "itemId": str(t.item_id)}
    if t.what != dashboards.METRIC:
        found = (saved.get_answer if t.what == dashboards.ANSWER else saved.get_result)(space, str(t.item_id))
        return {**base, "title": found.title if found else "", "savedAt": found.created_at.isoformat(timespec="seconds") if found else None}
    m = all_metrics.get(t.item_id)
    feed = m and tables.get(m.feed_id)
    if not feed:
        return {**base, "title": "", "why": "This metric is not available any more."}
    base |= {"title": m.name, "period": t.period, "metric": _metric(m), "forecast": None, "series": None, "cleaning": notices.of_feed(space, feed, m.definition)}
    if feed.current is None:
        return {**base, "why": f"The regular table {feed.name} is waiting for a file."}
    found = catalogue.kept(space, feed, m, t.period)
    if found is None:
        return {**base, "why": NO_VALUES}
    if found.problem:
        return {**base, "why": found.problem}
    short = catalogue.Series(found.values[-SHOWN_ON_TILE:], found.complete_to, found.without_date, found.open_rows, found.problem)
    return {**base, "why": "" if found.values else f"No {t.period} is finished in this data yet.", "series": _series(short, t.period), "forecast": why.outlook(found, m, t.period) if t.forecast else None}


SHOWN_ON_TILE = 26
SHOWN = 13                      # so many periods are in the small line of a watched figure


def _checked_rules(wanted: list[RuleSettings]) -> list:
    if len({r.kind for r in wanted}) != len(wanted):
        raise rules.Refused("There can be one rule of each kind.")
    return [(r.kind, rules.read(r.kind, r.settings), r.enabled) for r in wanted]


def _kpi(k: kpi_rows.Kpi, m: metric_rows.Metric, feed: feeds.Feed, s: Optional[catalogue.Series], cleaning: list) -> dict:
    """`why`: what a rule cannot say now, in words, so that silence is never taken for "all is well"."""
    values_now = {v.start: v.value for v in s.values} if s else {}
    last = s.values[-1].start if s and s.values else None
    shown = [{"kind": r.kind, "settings": r.settings, "enabled": r.enabled, "why": rules.judge(r.kind, r.settings, k.period, values_now, last).why_not if last and r.enabled else ""} for r in k.rules]
    short = s and _series(catalogue.Series(s.values[-SHOWN:], s.complete_to, s.without_date, s.open_rows, s.problem), k.period)
    return {"id": str(k.id), "metric": {**_metric(m), "feed": feed.name}, "period": k.period, "target": k.target, "rules": shown, "last": short, "cleaning": cleaning}


def _alert(a: kpi_rows.Alert, names: dict, cleaning: list) -> dict:
    return {"cleaning": cleaning, "id": str(a.id), "kind": a.kind, "kpiId": str(a.kpi_id) if a.kpi_id else None, "feedId": str(a.feed_id), "start": a.period_start.isoformat(), "sentence": words.sentence(a.kind, a.period_start, a.facts),
            "state": a.state, "note": a.note, "at": a.created_at.isoformat(timespec="seconds"), "handledAt": a.handled_at.isoformat(timespec="seconds") if a.handled_at else None,
            "handledBy": names.get(str(a.handled_by), workspaces.FORMER) if a.handled_at and names else None}


def _unknown_words(unknown: tuple) -> str:
    return " ".join(f"No row has “{value}” in {column}: check the spelling." for column, value in unknown[:3])


def _written(w: metric_specialist.Written) -> dict:
    note = _unknown_words(w.unknown)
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
            return {"success": True, "state": done.state, "reasons": reasons(done.reasons), "said": done.said, "feed": _feed(feeds.get(space, feed_id))}
        return answer(work)

    @app.post("/feeds/{feed_id}/leave-out")
    def leave_file_out(feed_id: str, req: HeldFile, space: Changes):
        def work():
            feed, file = feeds.as_id(feed_id), feeds.as_id(req.datasetId)
            return {"success": True} if feed and file and feeds.leave_out(space, feed, file) else NO_SUCH_FEED
        return answer(work)

    @app.post("/feeds/{feed_id}/daily")
    def daily_sheet(feed_id: str, req: DailySheet, space: Changes):
        """Only for owners. Switching it on reads the sheet once now, so that a wrong link is seen at once."""
        limit("medium", f"{space.person}:feeds")

        def work():
            found = feeds.get(space, feed_id)
            if found is None:
                return NO_SUCH_FEED
            before = schedules.of(space, schedules.FETCH, found.id)
            link = sheet.checked(req.link) if req.link else None
            if link is None and not (before and before.has_link):
                raise sheet.Refused("Paste the link of a shared Google Sheet or of a CSV or Excel file on Google Drive.")
            made = schedules.put(space, schedules.FETCH, found.id, None, time.fromisoformat(req.time), req.timeZone, req.enabled, link)
            if made.enabled:
                job_queue.start(space, job_queue.FETCH, settings={"schedule": str(made.id), "feed": str(found.id)})
            audit_log.record("daily_sheet_set", kind="on" if made.enabled else "off")
            return {"success": True, "schedule": _schedule(made, workspaces.names(space) if space.team else {})}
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
            return {"success": True, "metrics": [{**_metric(m), "feed": tables[m.feed_id].name, "last": _last(catalogue.kept(space, tables[m.feed_id], m, periods.WEEK), periods.WEEK),
                                                  "cleaning": notices.of_feed(space, tables[m.feed_id], m.definition)}
                                                 for m in metric_rows.list_all(space) if m.feed_id in tables]}
        return answer(work)

    @app.post("/metrics/preview")
    def preview_metric(req: Previewed, space: Changes):
        limit("medium", f"{space.person}:metrics")

        def work():
            found = feeds.get(space, req.feedId)
            if found is None:
                return NO_SUCH_FEED
            said, values_now, unknown = catalogue.preview(space, found, req.definition, req.period)
            return {"success": True, "sentence": said, "last": _last(values_now, req.period), "note": _unknown_words(unknown), "cleaning": notices.of_feed(space, found, req.definition if isinstance(req.definition.get("date"), str) else None)}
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
            return {"success": True, "metric": {**_metric(m), "feed": found.name}, "series": _series(shown, period), "cleaning": notices.of_feed(space, found, m.definition),
                    "versions": [{"version": n, "sentence": definition.sentence(definition.read(d)), "at": at.isoformat(timespec="seconds")} for n, d, at in metric_rows.versions_of(space, m.id)]}
        return answer(work)

    @app.get("/metrics/{metric_id}/why")
    def why_changed(metric_id: str, space: Reads, period: Literal["day", "week", "month"] = "week", start: Optional[date] = None, against: Literal["before", "year"] = "before"):
        """Where a change is. Reads only, and asks no AI."""
        limit("medium", f"{space.person}:metrics")

        def work():
            m = metric_rows.get(space, metric_id)
            found = m and feeds.get(space, m.feed_id)
            return {"success": True, "why": why.where(space, found, m, period, start, against)} if found else NO_SUCH_METRIC
        return answer(work)

    @app.post("/metrics/{metric_id}/explain")
    def explain(metric_id: str, req: Explained, space: Changes):
        """Saves why a metric changed, with a short text. The AI writes it from phrases that code made; without the AI the code does."""
        limit("medium", space.person)

        def work():
            m = metric_rows.get(space, metric_id)
            feed = m and feeds.get(space, m.feed_id)
            if not feed:
                return NO_SUCH_METRIC
            d, _ = catalogue.current(space, feed)
            about(d)
            found = why.where(space, feed, m, req.period, req.start, req.against)
            said, note = [], ""
            try:
                with privacy.about(space, [dataset_work.Open(space, d.url, d.name, d)]):
                    said = writer.summary(why.slots(found), "one change of a figure")
            except UserFacingError as e:
                note = str(e)
            now, _ = catalogue.current(space, feeds.get(space, m.feed_id) or feed)
            if saved.source_of(now) != saved.source_of(d):
                return {"success": False, "error": "The data changed while this was made. Please try again."}
            lines = [*({"text": t, "ai": True} for t in said), *({"text": t} for t in why.told(found))]
            item = uuid.uuid4()
            title = f"Why {m.name} changed, {found['after']['name']}"
            saved.save_result(space, item, saved.EXPLANATION, title, json.dumps({"success": True, "lines": lines, "why": found, "metric": str(m.id)}, ensure_ascii=False), [saved.source_of(d)])
            audit_log.record("explanation_saved")
            return {"success": True, "saved": str(item), "lines": lines, "note": note or ("" if said else "The AI wrote nothing that could be used, so the text is made by the app.")}
        return answer(work)

    @app.post("/metrics/investigate")
    def investigate(req: Investigated, space: Changes):
        """Understands the question and queues the work. The page follows it with /jobs/status; the answer is saved in the history."""
        limit("medium", space.person)

        def work():
            job, understood = investigation_job.ask(space, req.question)
            return {"success": True, "jobId": str(job), "understood": understood}
        return answer(work)

    @app.get("/metrics/{metric_id}/forecast")
    def metric_forecast(metric_id: str, space: Reads, period: Literal["day", "week", "month"] = "week"):
        limit("medium", f"{space.person}:metrics")

        def work():
            m = metric_rows.get(space, metric_id)
            found = m and feeds.get(space, m.feed_id)
            return {"success": True, "forecast": why.outlook(catalogue.series(space, found, m, period), m, period)} if found else NO_SUCH_METRIC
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

    # ── the Monitor page ─────────────────────────────────────────────────────
    def one_kpi(space, kpi_id) -> Optional[dict]:
        k = kpi_rows.get(space, kpi_id)
        m = k and metric_rows.get(space, k.metric_id)
        found = m and feeds.get(space, m.feed_id)
        return _kpi(k, m, found, catalogue.kept(space, found, m, k.period), notices.of_feed(space, found, m.definition)) if found else None

    @app.get("/kpis")
    def list_kpis(space: Reads):
        def work():
            tables, metrics = {f.id: f for f in feeds.list_all(space)}, {m.id: m for m in metric_rows.list_all(space)}
            found = [k for k in kpi_rows.list_all(space) if k.metric_id in metrics and k.feed_id in tables]
            return {"success": True, "checking": bool(checks.running(space)),
                    "kpis": [_kpi(k, metrics[k.metric_id], tables[k.feed_id], catalogue.kept(space, tables[k.feed_id], metrics[k.metric_id], k.period),
                                  notices.of_feed(space, tables[k.feed_id], metrics[k.metric_id].definition)) for k in found]}
        return answer(work)

    @app.post("/kpis")
    def make_kpi(req: NewKpi, space: Changes):
        def work():
            m = metric_rows.get(space, req.metricId)
            made = m and kpi_rows.make(space, m.id, m.feed_id, req.period, rules.number_or_none(req.target, "the target"), _checked_rules(req.rules))
            if not made:
                return NO_SUCH_METRIC
            audit_log.record("kpi_made")
            return {"success": True, "kpi": one_kpi(space, made)}
        return answer(work)

    @app.get("/kpis/{kpi_id}")
    def get_kpi(kpi_id: str, space: Reads):
        def work():
            found = one_kpi(space, kpi_id)
            return {"success": True, "kpi": found} if found else NO_SUCH_KPI
        return answer(work)

    @app.patch("/kpis/{kpi_id}")
    def change_kpi(kpi_id: str, req: KpiChange, space: Changes):
        def work():
            k = kpi_rows.get(space, kpi_id)
            if k is None or not kpi_rows.change(space, k, rules.number_or_none(req.target, "the target"), _checked_rules(req.rules)):
                return NO_SUCH_KPI
            audit_log.record("kpi_changed")
            return {"success": True, "kpi": one_kpi(space, k.id)}
        return answer(work)

    @app.get("/kpis/{kpi_id}/deletion")
    def kpi_deletion(kpi_id: str, space: Changes):
        return answer(lambda: tools.goes_with(goes_with.kpi(space, kpi_id), NO_SUCH_KPI))

    @app.delete("/kpis/{kpi_id}")
    def delete_kpi(kpi_id: str, space: Changes):
        def work():
            return goes_with.kpi(space, kpi_id) is not None and kpi_rows.erase(space, feeds.as_id(kpi_id))
        return deleted(space, "kpi_deleted", NO_SUCH_KPI, work)

    def alert_now(space, a: kpi_rows.Alert) -> dict:
        return _alert(a, workspaces.names(space) if space.team else {}, _open_points(space, a, _watched(space)))

    @app.get("/alerts")
    def list_alerts(space: Reads, state: Literal["open", "seen", "closed", "all", "count"] = "open"):
        """"count": only how many are open, for the header."""
        def work():
            out = {"success": True, "open": kpi_rows.count_open(space)}
            if state == "count":
                return out
            names, watched = workspaces.names(space) if space.team else {}, _watched(space)
            return {**out, "alerts": [_alert(a, names, _open_points(space, a, watched)) for a in kpi_rows.alerts(space, None if state == "all" else state)]}
        return answer(work)

    @app.get("/alerts/{alert_id}")
    def one_alert(alert_id: str, space: Reads):
        def work():
            found = kpi_rows.alert(space, alert_id)
            return {"success": True, "alert": alert_now(space, found)} if found else NO_SUCH_ALERT
        return answer(work)

    @app.patch("/alerts/{alert_id}")
    def handle_alert(alert_id: str, req: AlertChange, space: Changes):
        def work():
            found = kpi_rows.alert(space, alert_id)
            if found is None or not kpi_rows.handle(space, found.id, req.state, req.note):
                return NO_SUCH_ALERT
            audit_log.record("alert_handled", kind=req.state)
            return {"success": True, "alert": alert_now(space, kpi_rows.alert(space, found.id))}
        return answer(work)

    # ── work that comes back by itself ───────────────────────────────────────
    @app.get("/schedules")
    def list_schedules(space: Reads):
        def work():
            names = workspaces.names(space) if space.team else {}
            return {"success": True, "mayChange": space.role == "owner", "schedules": [_schedule(s, names) for s in schedules.list_all(space)]}
        return answer(work)

    @app.get("/schedules/{schedule_id}")
    def one_schedule(schedule_id: str, space: Reads):
        def work():
            found = schedules.get(space, schedule_id)
            return {"success": True, "schedule": _schedule(found, workspaces.names(space) if space.team else {})} if found else NO_SUCH_SCHEDULE
        return answer(work)

    # ── dashboards ───────────────────────────────────────────────────────────
    def opened(space, dashboard_id) -> dict:
        found = dashboards.get(space, dashboard_id)
        if found is None:
            return NO_SUCH_DASHBOARD
        tables, every = {f.id: f for f in feeds.list_all(space)}, {m.id: m for m in metric_rows.list_all(space)}
        return {"success": True, "dashboard": {"id": str(found.id), "name": found.name, "checking": bool(checks.running(space)), "tiles": [_tile(space, t, tables, every) for t in found.tiles]}}

    @app.get("/dashboards")
    def list_dashboards(space: Reads):
        return answer(lambda: {"success": True, "dashboards": [{"id": str(d.id), "name": d.name, "tiles": len(d.tiles)} for d in dashboards.list_all(space)]})

    @app.post("/dashboards")
    def make_dashboard(req: DashboardName, space: Changes):
        def work():
            made = dashboards.make(space, req.name)
            audit_log.record("dashboard_made")
            return opened(space, made)
        return answer(work)

    @app.get("/dashboards/{dashboard_id}")
    def one_dashboard(dashboard_id: str, space: Reads):
        limit("medium", f"{space.person}:metrics")
        return answer(lambda: opened(space, dashboard_id))

    @app.patch("/dashboards/{dashboard_id}")
    def change_dashboard(dashboard_id: str, req: DashboardChange, space: Changes):
        def work():
            wanted = feeds.as_id(dashboard_id)
            if wanted is None or not dashboards.change(space, wanted, req.name, req.order):
                return NO_SUCH_DASHBOARD
            audit_log.record("dashboard_changed")
            return opened(space, wanted)
        return answer(work)

    @app.post("/dashboards/{dashboard_id}/pin")
    def pin(dashboard_id: str, req: Pinned, space: Changes):
        def work():
            wanted, item = feeds.as_id(dashboard_id), feeds.as_id(req.id)
            if req.what == dashboards.RESULT:
                found = saved.get_result(space, req.id)
                if found is not None and found.kind == saved.REPORT:
                    raise feeds.Refused("A whole report does not fit on a tile. Pin one of its follow-ups, or a metric.")
            made = dashboards.pin(space, wanted, req.what, item, req.period, req.forecast) if wanted and item else None
            if made is None:
                return NO_SUCH_DASHBOARD
            audit_log.record("dashboard_changed")
            return opened(space, wanted)
        return answer(work)

    @app.post("/dashboards/{dashboard_id}/unpin")
    def unpin(dashboard_id: str, req: TileRef, space: Changes):
        def work():
            found, tile = dashboards.get(space, dashboard_id), feeds.as_id(req.tileId)
            if found is None or not any(t.id == tile for t in found.tiles) or not dashboards.unpin(space, tile):
                return NO_SUCH_DASHBOARD
            audit_log.record("dashboard_changed")
            return opened(space, found.id)
        return answer(work)

    @app.get("/dashboards/{dashboard_id}/deletion")
    def dashboard_deletion(dashboard_id: str, space: Changes):
        return answer(lambda: tools.goes_with(goes_with.dashboard(space, dashboard_id), NO_SUCH_DASHBOARD))

    @app.delete("/dashboards/{dashboard_id}")
    def delete_dashboard(dashboard_id: str, space: Changes):
        def work():
            return goes_with.dashboard(space, dashboard_id) is not None and dashboards.erase(space, feeds.as_id(dashboard_id))
        return deleted(space, "dashboard_deleted", NO_SUCH_DASHBOARD, work)

    @app.post("/metrics/from-answer")
    def metric_from_answer(req: AnswerRef, space: Changes):
        """The calculation of a saved answer, filled into the form of a metric. No AI, and nothing is saved."""
        limit("medium", f"{space.person}:metrics")

        def work():
            found = saved.get_answer(space, req.answerId)
            if found is None or not found.used:
                return {"success": False, "error": "This answer is not available, or is not about a dataset."}
            feed, wanted = catalogue.from_answer(space, found.used[0].dataset_id, found.body.get("plan"))
            return {"success": True, "feedId": str(feed.id), "written": {"name": found.title[:80], "definition": wanted.to_dict(), "sentence": definition.sentence(wanted), "note": ""}}
        return answer(work)

    # ── weekly briefs ────────────────────────────────────────────────────────
    def names_of(space) -> dict:
        return workspaces.names(space) if space.team else {}

    @app.get("/briefs")
    def list_briefs(space: Reads):
        def work():
            names, plan = names_of(space), schedules.of(space, schedules.BRIEF)
            found, week = brief_rows.list_all(space), brief_rows.week_of(datetime.now(timezone.utc), plan.time_zone if plan else schedules.ZONE)
            missing = brief_facts.missing(space, week) if space.may_change and not any(b.week == week for b in found) else []
            return {"success": True, "briefs": [_brief_row(b, names) for b in found], "schedule": _schedule(plan, names) if plan else None, "making": brief_rows.making(space),
                    "week": {"start": week.isoformat(), "name": periods.name(week, periods.WEEK), "missing": missing, "watched": bool(kpi_rows.list_all(space))},
                    "mayDownload": space.may_change or policy.read(space).viewers_download}
        return answer(work)

    @app.post("/briefs")
    def make_brief(req: NewBrief, space: Changes):
        """A draft for the last week that is over. A worker makes it."""
        limit("medium", f"{space.person}:briefs")

        def work():
            plan = schedules.of(space, schedules.BRIEF)
            week = brief_rows.week_of(datetime.now(timezone.utc), plan.time_zone if plan else schedules.ZONE)
            begin(space, week, False, req.without)
            return {"success": True}
        return answer(work)

    def begin(space, week, again: bool, without: bool) -> None:
        if not kpi_rows.list_all(space):
            raise brief_facts.Refused(brief_facts.NOTHING_WATCHED)
        late = brief_facts.missing(space, week)
        if late and not without:
            raise brief_facts.Refused(f"The data for this week is not complete yet: {', '.join(m['feed'] for m in late)}.")
        if len(late) == len({k.feed_id for k in kpi_rows.list_all(space)}):
            raise brief_facts.Refused(brief_facts.NO_DATA)
        brief_job.ask(space, week, again, without)

    @app.post("/briefs/schedule")
    def brief_schedule(req: BriefSchedule, space: Changes):
        def work():
            made = schedules.put(space, schedules.BRIEF, None, req.weekday, time.fromisoformat(req.time), req.timeZone, req.enabled)
            audit_log.record("brief_schedule", kind="on" if made.enabled else "off")
            return {"success": True, "schedule": _schedule(made, names_of(space))}
        return answer(work)

    @app.get("/briefs/{brief_id}")
    def one_brief(brief_id: str, space: Reads):
        def work():
            found = brief_rows.get(space, brief_id)
            return {"success": True, "brief": _brief(found, names_of(space))} if found else NO_SUCH_BRIEF
        return answer(work)

    @app.patch("/briefs/{brief_id}")
    def change_brief(brief_id: str, req: BriefText, space: Changes):
        def work():
            found = brief_rows.get(space, brief_id)
            if found is None:
                return NO_SUCH_BRIEF
            if found.state != brief_rows.DRAFT:
                return DECIDED["decided"]
            if found.sha256 != req.seen:
                return DECIDED["changed"]
            lines = brief_text.changed(found.lines, found.facts, req.lines, brief_rows.writer_no(space, found.id))
            if not brief_rows.write(space, found.id, req.seen, lines):
                return DECIDED["changed"]
            audit_log.record("brief_changed")
            return {"success": True, "brief": _brief(brief_rows.get(space, brief_id), names_of(space))}
        return answer(work)

    @app.post("/briefs/{brief_id}/write")
    def write_brief(brief_id: str, space: Changes):
        """"Write it again": up to three times for a draft."""
        limit("medium", space.person)

        def work():
            found = brief_rows.get(space, brief_id)
            if found is None:
                return NO_SUCH_BRIEF
            done = brief_job.write(space, found.id, by_hand=True)
            audit_log.record("brief_written")
            return {"success": True, "brief": _brief(brief_rows.get(space, brief_id), names_of(space)), "note": "" if done else "The AI wrote nothing that could be used, so the text is as it was."}
        return answer(work)

    @app.post("/briefs/{brief_id}/decide")
    def decide_brief(brief_id: str, req: BriefDecision, space: Changes):
        """The only place where a brief is approved: a request of a signed-in person, for the text and the facts that were shown."""
        def work():
            wanted = feeds.as_id(brief_id)
            how = brief_rows.decide(space, wanted, req.seen, req.approve) if wanted else "none"
            if how == "data":
                begin(space, brief_rows.get(space, wanted).week, True, True)
            if how != "done":
                return DECIDED[how]
            audit_log.record("brief_decided", kind="approved" if req.approve else "rejected")
            return {"success": True, "brief": _brief(brief_rows.get(space, wanted), names_of(space))}
        return answer(work)

    @app.post("/briefs/{brief_id}/again")
    def brief_again(brief_id: str, req: NewBrief, space: Changes):
        """A new draft for the week of this one. An approved brief stays until the new one is approved."""
        limit("medium", f"{space.person}:briefs")

        def work():
            found = brief_rows.get(space, brief_id)
            if found is None:
                return NO_SUCH_BRIEF
            begin(space, found.week, True, req.without)
            return {"success": True}
        return answer(work)

    # ── what the workspace remembers ─────────────────────────────────────────
    def to_remember(space, req: ToRemember) -> tuple:
        """(what would be saved, the regular table, the metric)."""
        metric = metric_rows.get(space, req.metricId) if req.kind == memory_rows.WORD and req.metricId else None
        feed_id = str(metric.feed_id) if metric else req.feedId if req.kind != memory_rows.WORD else None
        feed = feeds.get(space, feed_id) if feed_id else None
        if feed_id and feed is None:
            raise remembered.Refused(NO_SUCH_FEED["error"])
        return remembered.checked(space, req.kind, req.text, feed, metric, req.rule), feed, metric

    def about_entry(found: remembered.Checked) -> dict:
        return {"sentence": found.sentence, "rows": found.rows, "of": found.of}

    @app.get("/memory")
    def list_memory(space: Reads):
        def work():
            names = names_of(space)
            return {"success": True, "entries": [_entry(e, names) for e in memory_rows.list_all(space)], "most": memory_rows.MOST}
        return answer(work)

    @app.post("/memory/preview")
    def preview_memory(req: ToRemember, space: Changes):
        """Exactly what "Remember this" would save. Nothing is saved."""
        limit("medium", f"{space.person}:metrics")
        return answer(lambda: {"success": True, **about_entry(to_remember(space, req)[0])})

    @app.post("/memory")
    def remember(req: ToRemember, space: Changes):
        limit("medium", f"{space.person}:metrics")

        def work():
            found, feed, metric = to_remember(space, req)
            made = memory_rows.make(space, req.kind, found.content, None if req.kind == memory_rows.WORD else feed and feed.id, metric and metric.id)
            audit_log.record("memory_added", kind=req.kind)
            return {"success": True, "entry": _entry(memory_rows.get(space, made), names_of(space))}
        return answer(work)

    @app.patch("/memory/{entry_id}")
    def switch_memory(entry_id: str, req: Switched, space: Changes):
        def work():
            wanted = feeds.as_id(entry_id)
            if wanted is None or not memory_rows.switch(space, wanted, req.enabled):
                return NO_SUCH_ENTRY
            audit_log.record("memory_changed")
            return {"success": True, "entry": _entry(memory_rows.get(space, wanted), names_of(space))}
        return answer(work)

    @app.get("/memory/{entry_id}/deletion")
    def memory_deletion(entry_id: str, space: Changes):
        return answer(lambda: tools.goes_with(goes_with.memory(space, entry_id), NO_SUCH_ENTRY))

    @app.delete("/memory/{entry_id}")
    def forget(entry_id: str, space: Changes):
        def work():
            return goes_with.memory(space, entry_id) is not None and memory_rows.erase(space, feeds.as_id(entry_id))
        return deleted(space, "memory_deleted", NO_SUCH_ENTRY, work)

    @app.get("/briefs/{brief_id}/deletion")
    def brief_deletion(brief_id: str, space: Changes):
        return answer(lambda: tools.goes_with(goes_with.brief(space, brief_id), NO_SUCH_BRIEF))

    @app.delete("/briefs/{brief_id}")
    def delete_brief(brief_id: str, space: Changes):
        def work():
            return goes_with.brief(space, brief_id) is not None and brief_rows.erase(space, feeds.as_id(brief_id))
        return deleted(space, "brief_deleted", NO_SUCH_BRIEF, work)
