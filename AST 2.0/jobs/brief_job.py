"""
brief_job.py - makes the draft of a weekly brief: when its schedule is due (jobs/clock.py), when the data it waited for has come
(jobs/check_job.py), or because a person asks. The draft is a proposal. No job approves one.

The settings: {"schedule", "due"} from the clock, or {"week": 20261214} with "again" (a new draft beside or instead of what is there) and
"without" (tables that do not hold the whole week are left out). Making it twice changes nothing: a week gets one draft by itself.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from audit import audit_log
from briefs import facts, text
from jobs.lease import Lease
from storage import brief_rows, database, in_use, job_queue, owner as acting, schedules
from storage.job_queue import Job


def number(week: date) -> int:
    return week.year * 10000 + week.month * 100 + week.day


def _week(job: Job) -> date | None:
    n = job.settings.get("week")
    if n:
        return date(n // 10000, n // 100 % 100, n % 100)
    found = schedules.get(job.owner, job.settings.get("schedule"))
    return found and brief_rows.week_of(datetime.fromtimestamp(job.settings["due"], timezone.utc), found.time_zone)


def run(job: Job, lease: Lease) -> bool:
    space, again = job.owner, bool(job.settings.get("again"))
    with in_use.working(space), acting.acting_for(space):
        lease.at("computing")
        week = _week(job)
        if week and (again or not brief_rows.has_one(space, week)) and (job.settings.get("without") or not facts.missing(space, week)):
            try:
                found = facts.gather(space, week, lambda: not lease.lost and not in_use.is_stopped(space))
            except facts.Refused:
                found = None                                    # the page says what is missing
            in_use.refuse_if_stopped(space)
            if found and not lease.lost and brief_rows.add(space, week, found.facts, text.written(found.facts), found.metric_versions, found.sources, again):
                audit_log.record("brief_made")
        with database.transaction(space) as conn:
            return job_queue.end(conn, job, "done")


def ask(space, week: date, again: bool, without: bool) -> None:
    """For a person."""
    job_queue.start(space, job_queue.BRIEF, settings={"week": number(week), "again": again, "without": without})


def follow(conn, space) -> bool:
    """After newer data was computed, in the same transaction: the draft that waited for it."""
    week = brief_rows.to_make(conn, space)
    if week is None:
        return False
    about = job_queue.KINDS[job_queue.BRIEF]
    return conn.execute("INSERT INTO jobs (workspace_id, kind, lane, retries, settings) VALUES (%s, %s, %s, %s, %s::jsonb) ON CONFLICT DO NOTHING",
                        (str(space), job_queue.BRIEF, about.lane, about.retries, f'{{"week": {number(week)}}}')).rowcount == 1


def failed(job: Job, _error: BaseException) -> None:
    with database.transaction(job.owner) as conn:
        job_queue.end(conn, job, "failed")
