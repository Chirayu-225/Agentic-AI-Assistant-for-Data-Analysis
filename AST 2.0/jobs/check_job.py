"""
check_job.py - the check of one regular table, done by a worker (monitoring/watch.py). It never calls the AI, so after a crash it is
simply done again.

Before it ends, it asks whether something changed since it began (storage/checks.py). Then it looks once more: the change was recorded
while this check was running, and no other job was added for it.
"""
from __future__ import annotations

from jobs import brief_job
from jobs.lease import Lease, Lost
from monitoring import watch
from storage import checks, database, in_use, job_queue, owner as acting
from storage.job_queue import Job

ROUNDS = 10


def run(job: Job, lease: Lease) -> bool:
    space, feed_id = job.owner, job.settings.get("feed")
    with in_use.working(space), acting.acting_for(space):
        for _ in range(ROUNDS):
            lease.at("checking")
            with database.transaction(space) as conn:
                before = checks.seen(conn, space, feed_id)
            watch.run(space, feed_id, still=lambda: not lease.lost and not in_use.is_stopped(space))
            in_use.refuse_if_stopped(space)
            with database.transaction(space) as conn:
                if not job_queue.is_ours(conn, job):        # locks the row: whoever changes something now waits, and then adds a new job
                    raise Lost()
                if checks.seen(conn, space, feed_id) == before:
                    job_queue.end(conn, job, "done")
                    waited = brief_job.follow(conn, space)
                    break
        else:
            with database.transaction(space) as conn:
                return not job_queue.end(conn, job, "failed")
    if waited:
        job_queue.wake_workers()
    return True


def failed(job: Job, _error: BaseException) -> None:
    with database.transaction(job.owner) as conn:
        job_queue.end(conn, job, "failed")
