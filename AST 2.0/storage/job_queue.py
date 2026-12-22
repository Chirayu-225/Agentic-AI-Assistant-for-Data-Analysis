"""
job_queue.py - the jobs that a worker does, one row each in the accounts database (storage/migrations/0010_jobs.sql).

    add(conn, owner, document_id)      in the caller's transaction. Raises TooMany
    take()                             for a worker: the next job of any user, or None
    renew / put_back                   while it runs; False when it is not this attempt's any more
    end(conn, job, status)             in the transaction that records the result; False likewise, and then record nothing
    of_document(owner, id) / cancel    for its user

A running job belongs to its worker for LEASE_S seconds at a time (jobs/lease.py renews that). When the time ran out, the worker is
gone: the job is given to another one, once, and marked interrupted the second time. Each attempt has a number, and everything a
worker writes asks for its number, so a worker that comes back late changes nothing.

A row holds ids and the state, never a file name, a content or a question.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Optional

from storage import database, work_locks

LEASE_S = 45
RENEW_S = 10
MAX_WAITING = 5                     # for each user
INDEX = "index_document"
WORKER = ("worker", "any")          # the lock each worker shares while it lives


class TooMany(RuntimeError):
    """str(e) is written for the user."""

    def __init__(self):
        super().__init__(f"You already have {MAX_WAITING} documents waiting to be indexed. Try again when one of them is done.")


@dataclass(frozen=True)
class Job:
    id: uuid.UUID
    owner: str
    kind: str
    document_id: uuid.UUID
    attempt: int


@dataclass(frozen=True)
class State:
    status: str                     # waiting, running, done, failed, interrupted, cancelled
    stage: Optional[str]
    done: Optional[int]
    total: Optional[int]
    elapsed: float                  # seconds: of the attempt that runs, or since it began to wait
    before: Optional[int]           # of a waiting job: how many come first

    @property
    def open(self) -> bool:
        return self.status in ("waiting", "running")


def add(conn, owner, document_id: uuid.UUID, here: bool = False) -> Job:
    """`here`: the caller does the job itself, now, so it does not wait for a worker."""
    owner = str(owner)
    if here:
        row = conn.execute("INSERT INTO jobs (user_id, kind, document_id, status, attempt, started_at, lease_until) VALUES (%s, %s, %s, 'running', 1, "
                           "clock_timestamp(), clock_timestamp() + make_interval(secs => %s)) RETURNING id, attempt", (owner, INDEX, document_id, LEASE_S)).fetchone()
        return Job(row[0], owner, INDEX, document_id, row[1])
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (work_locks.number("adding a job", owner),))      # so that two at once are both counted
    if conn.execute("SELECT count(*) FROM jobs WHERE user_id = %s AND status = 'waiting'", (owner,)).fetchone()[0] >= MAX_WAITING:
        raise TooMany()
    row = conn.execute("INSERT INTO jobs (user_id, kind, document_id) VALUES (%s, %s, %s) RETURNING id, attempt", (owner, INDEX, document_id)).fetchone()
    return Job(row[0], owner, INDEX, document_id, row[1])


def is_open(conn, owner, document_id: uuid.UUID) -> bool:
    return conn.execute("SELECT EXISTS (SELECT 1 FROM jobs WHERE document_id = %s AND user_id = %s AND status IN ('waiting', 'running'))",
                        (document_id, str(owner))).fetchone()[0]


def wake_workers() -> None:
    """After the transaction. A worker that misses this looks by itself every few seconds."""
    work_locks.send(do="job")


def take() -> Optional[Job]:
    with database.transaction() as conn:
        row = conn.execute("SELECT job, owner, job_kind, document, number FROM ast_take_job(%s)", (LEASE_S,)).fetchone()
    return Job(row[0], str(row[1]), *row[2:]) if row else None


_OURS = " WHERE id = %s AND user_id = %s AND attempt = %s AND status = 'running'"


def renew(job: Job, stage: Optional[str] = None, done: Optional[int] = None, total: Optional[int] = None) -> bool:
    with database.transaction(job.owner) as conn:
        return conn.execute("UPDATE jobs SET lease_until = clock_timestamp() + make_interval(secs => %s), stage = %s, stage_done = %s, stage_total = %s" + _OURS,
                            (LEASE_S, stage, done, total, job.id, job.owner, job.attempt)).rowcount == 1


def put_back(job: Job, seconds: float = 0) -> bool:
    """It waits again and is not taken for so many seconds. This is not counted as a crash."""
    with database.transaction(job.owner) as conn:
        done = conn.execute("UPDATE jobs SET status = 'waiting', lease_until = NULL, stage = NULL, stage_done = NULL, stage_total = NULL, "
                            "not_before = clock_timestamp() + make_interval(secs => %s)" + _OURS, (seconds, job.id, job.owner, job.attempt)).rowcount == 1
    return done


def end(conn, job: Job, status: str) -> bool:
    return conn.execute("UPDATE jobs SET status = %s, ended_at = clock_timestamp(), lease_until = NULL" + _OURS,
                        (status, job.id, job.owner, job.attempt)).rowcount == 1


def cancel(conn, owner, document_id: uuid.UUID) -> bool:
    return conn.execute("UPDATE jobs SET status = 'cancelled', ended_at = clock_timestamp(), lease_until = NULL "
                        "WHERE document_id = %s AND user_id = %s AND status IN ('waiting', 'running')", (document_id, str(owner))).rowcount == 1


def of_document(owner, document_id: uuid.UUID) -> Optional[State]:
    """The latest job of this document. One whose worker is gone is shown as waiting: that is what becomes of it."""
    with database.transaction(owner) as conn:
        row = conn.execute("SELECT CASE WHEN status = 'running' AND lease_until < clock_timestamp() THEN 'waiting' ELSE status END, stage, stage_done, stage_total, "
                           "extract(epoch FROM coalesce(ended_at, clock_timestamp()) - CASE WHEN status = 'waiting' THEN created_at ELSE coalesce(started_at, created_at) END)::float8 "
                           "FROM jobs WHERE document_id = %s AND user_id = %s ORDER BY created_at DESC, id LIMIT 1", (document_id, str(owner))).fetchone()
        if row is None:
            return None
        before = conn.execute("SELECT ast_jobs_before(%s)", (document_id,)).fetchone()[0] if row[0] == "waiting" else None
    return State(*row[:4], elapsed=round(max(row[4], 0), 1), before=before)


def worker_is_running() -> bool:
    """Every worker holds a shared lock as long as it lives; one that was killed loses it at once."""
    number = work_locks.number(*WORKER) & (2 ** 64 - 1)
    with database.transaction() as conn:
        return conn.execute("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted AND objsubid = 1 AND classid::bigint = %s "
                            "AND objid::bigint = %s AND database = (SELECT oid FROM pg_database WHERE datname = current_database()))",
                            (number >> 32, number & 0xFFFFFFFF)).fetchone()[0]
