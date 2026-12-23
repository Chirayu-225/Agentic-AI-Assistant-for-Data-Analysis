"""
fetch_job.py - reads the shared sheet of a regular table, when its time has come (jobs/clock.py). Asks no AI, so after a crash it is
done again: the same file is one dataset, and arrives once.

It works for the owner who switched it on. Whoever is no owner any more when it begins, or when the file is there, gets nothing done.
"""
from __future__ import annotations

from audit import audit_log
from jobs.lease import Lease
from monitoring import sheet
from storage import database, in_use, job_queue, owner as acting, schedules
from storage.job_queue import Job


def _still(job: Job, lease: Lease, schedule_id) -> bool:
    return not lease.lost and not in_use.is_stopped(job.owner) and schedules.is_theirs(job.owner, schedule_id)


def run(job: Job, lease: Lease) -> bool:
    space, wanted = job.owner, job.settings.get("schedule")
    with in_use.working(space), acting.acting_for(space):
        lease.at("fetching")
        link = schedules.link_of(space, wanted)
        found = schedules.get(space, wanted)
        if link and found and _still(job, lease, wanted):
            done = sheet.fetch(space, found.feed_id, link, found.time_zone, lambda: _still(job, lease, wanted))
            schedules.tried(space, found.id, done.state, done.said)
            audit_log.record("daily_sheet", kind=done.state)
        in_use.refuse_if_stopped(space)
        with database.transaction(space) as conn:
            return job_queue.end(conn, job, "done")


def failed(job: Job, _error: BaseException) -> None:
    schedules.tried(job.owner, job.settings.get("schedule"), sheet.FAILED, "The sheet could not be read. It is tried again tomorrow.")
    with database.transaction(job.owner) as conn:
        job_queue.end(conn, job, "failed")
