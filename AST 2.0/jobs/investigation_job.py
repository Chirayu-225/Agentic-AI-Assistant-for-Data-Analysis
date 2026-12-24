"""
investigation_job.py - an investigation in the worker (agents/investigation.py), and its first part, which happens when a person asks.

    ask(space, question)       understands the question, queues the job, and returns (its id, what was understood)
    run(job, lease)            does the steps and saves the answer in the history

The settings hold ids, numbers and key words: what was understood, never the question. A job that calls the AI is not started again by
itself, so an investigation that was interrupted is asked for again by the person.
"""
from __future__ import annotations

import contextlib
import json
import uuid
from datetime import date

from agents import investigation
from audit import audit_log
from jobs import ai_calls, dataset as dataset_work, privacy
from jobs.lease import Lease, Lost
from llm import resilience
from metrics import catalogue, notices, periods, source
from storage import database, feeds, in_use, job_queue, metric_rows, owner as acting, saved
from storage.job_queue import Job

CHANGED = "The data or the metric changed while this was made. Please ask again."
FAILED = "This could not be finished because of a problem on our side. Please try again."


def ask(space, question: str) -> tuple[uuid.UUID, str]:
    budget = investigation.Budget()

    @contextlib.contextmanager
    def asks_ai(tables: list):
        opened = [catalogue.current(space, f)[0] for f in tables]
        with privacy.about(space, [dataset_work.Open(space, d.url, d.name, d) for d in opened]), ai_calls.asking(budget.call):
            yield {str(d.id): source.read(space, d) for d in opened}
    asked = investigation.understand(space, question, asks_ai)
    feed = feeds.get(space, asked.metric.feed_id)
    if feed is None:
        raise investigation.Refused(CHANGED)
    dataset, _ = catalogue.current(space, feed)
    settings = {"metric": asked.metric.id, "version": asked.metric.version_no, "kind": asked.kind, "period": asked.period, "ahead": asked.ahead, "by_ai": asked.by_ai, "calls": budget.calls}
    if asked.start:
        settings["start"] = asked.start.toordinal()
    job, _ = job_queue.start(space, job_queue.INVESTIGATE, dataset.id, settings)
    kind = investigation.KINDS[asked.kind]
    return job, f"{asked.metric.name}: {kind}, by {asked.period}" + (f", {periods.name(asked.start, asked.period)}" if asked.start else "")


def _say(job: Job, sentence: str) -> bool:
    with database.transaction(job.owner) as conn:
        if not job_queue.end(conn, job, "failed", response=saved.pack({"version": None}, json.dumps({"success": False, "error": sentence}, ensure_ascii=False))):
            raise Lost()
    return False


def run(job: Job, lease: Lease) -> bool:
    space, s = job.owner, job.settings
    with in_use.working(space), acting.acting_for(space):
        lease.at("reading")
        metric = metric_rows.get(space, s["metric"])
        feed = metric and feeds.get(space, metric.feed_id)
        if not feed or metric.version_no != s["version"]:
            return _say(job, CHANGED)
        dataset, _ = catalogue.current(space, feed)
        if dataset.id != job.dataset_id:
            return _say(job, CHANGED)
        budget = investigation.Budget(still=lambda _step: lease.at("working"), calls=s["calls"])

        def before_call() -> None:
            budget.call()
            lease.before_ai_call()
        asked = investigation.Asked(s["kind"], metric, s["period"], date.fromordinal(s["start"]) if "start" in s else None, s["ahead"], s["by_ai"])
        try:
            with privacy.about(space, [dataset_work.Open(space, dataset.url, dataset.name, dataset)]), ai_calls.asking(before_call), resilience.request_deadline(investigation.MOST_SECONDS):
                found = investigation.run(space, asked, budget)
        except (investigation.Refused, catalogue.Refused) as e:
            return _say(job, str(e))
        lease.finishing()
        found["cleaning"] = notices.of_feed(space, feed, metric.definition)
        now = feeds.get(space, metric.feed_id)
        if now is None or not now.current or saved.source_of(catalogue.current(space, now)[0]) != saved.source_of(dataset) or metric_rows.get(space, metric.id) != metric:
            return _say(job, CHANGED)
        import psycopg
        item = uuid.uuid4()

        def also(conn) -> None:
            if not job_queue.end(conn, job, "done", result_id=item):
                raise Lost()
        try:
            saved.save_result(space, item, saved.INVESTIGATION, found["title"], json.dumps(found, ensure_ascii=False), [saved.source_of(dataset)], also=also)
        except (psycopg.errors.ForeignKeyViolation, psycopg.errors.InsufficientPrivilege):          # deleted meanwhile, or no editor any more
            raise Lost() from None
        audit_log.record("investigated")
        return True


def failed(job: Job, _error: BaseException) -> None:
    with contextlib.suppress(Lost):
        _say(job, FAILED)
