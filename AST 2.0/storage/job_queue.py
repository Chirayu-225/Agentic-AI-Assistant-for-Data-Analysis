"""
job_queue.py - the jobs that a worker does, one row each in the accounts database (storage/migrations/0010 and 0011).

    start(owner, kind, dataset_id)     puts a job into the queue: (its id, whether it is new). Raises TooMany
    add(conn, owner, kind, ...)        the same in the caller's transaction, for a job that belongs to another record
    take(lane)                         for a worker: the next job of any user, or None
    renew / put_back                   while it runs; False when it is not this attempt's any more
    end(conn, job, status, ...)        in the transaction that records the result; False likewise, and then record nothing
    get / latest / cancel              for its user

A NEW KIND OF JOB is a line in KINDS and a function in jobs/worker.py. The table and this file stay as they are. A job is about one
document, one dataset or neither, and may have settings: ids, numbers, switches and single key words. Nothing else is accepted, here
and in the database: never a file name, a content or a question. What it answers is in job_results, not in its row.

A running job belongs to its worker for LEASE_S seconds at a time (jobs/lease.py renews that). When the time ran out, the worker is
gone: the job is given to another one as often as its kind allows, and then marked interrupted. A job that calls the AI is never
started again by itself. Each attempt has a number, and everything a worker writes asks for its number, so a worker that comes back
late changes nothing.

Jobs of different lanes do not wait for each other.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from storage import database, work_locks
from storage.space import Person, Space

LEASE_S = 45
RENEW_S = 10
MAX_WAITING = 5                     # for each user and lane
SHORT, LONG, CHECKS = "short", "long", "checks"      # checks: of regular tables, so that nobody's own work waits for them
FINISHING = "finishing"             # the stage from which on a job is not cancelled any more: it is saving its result
WORKER = ("worker", "any")          # the lock each worker shares while it lives


@dataclass(frozen=True)
class Kind:
    lane: str
    retries: int                    # after a crash, by itself. 0 for every kind that calls the AI
    too_many: str = "jobs waiting"


INDEX, REPORT, AGENT, CHECK, FETCH = "index_document", "auto_analyze", "clean_agent", "check_feed", "fetch_feed"
BRIEF, INVESTIGATE, CLEAN = "make_brief", "investigate", "clean_file"
KINDS: dict[str, Kind] = {
    INDEX: Kind(SHORT, 1, "documents waiting to be indexed"),
    REPORT: Kind(LONG, 0),
    AGENT: Kind(LONG, 0),
    INVESTIGATE: Kind(LONG, 0),
    CLEAN: Kind(LONG, 1, "files waiting to be cleaned"),
    CHECK: Kind(CHECKS, 3),
    BRIEF: Kind(CHECKS, 2),             # added by the clock too
    FETCH: Kind(CHECKS, 2),             # added by the clock, with the same two numbers (migration 0034)
}


class TooMany(RuntimeError):
    """str(e) is written for the user."""

    def __init__(self, what: str = "jobs waiting"):
        super().__init__(f"You already have {MAX_WAITING} {what}. Try again when one of them is done.")


@dataclass(frozen=True)
class Job:
    id: uuid.UUID
    owner: Space                    # the workspace, and the person who started it: the job is done for that person
    kind: str
    document_id: Optional[uuid.UUID]
    attempt: int
    dataset_id: Optional[uuid.UUID] = None
    settings: dict = field(default_factory=dict)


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


@dataclass(frozen=True)
class Found:
    """A job as its user may see it, with what it answered."""
    id: uuid.UUID
    kind: str
    dataset_id: Optional[uuid.UUID]
    state: State
    ended_at: Optional[datetime]
    response: Optional[bytes]
    result_id: Optional[uuid.UUID]


_WORD = re.compile(r"[0-9a-f-]{32,36}|[a-z_]{1,40}")


def _plain(settings: Optional[dict]) -> str:
    """The settings as JSON, or ValueError when they hold a text. The database checks the same."""
    def check(value) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                check(str(k)), check(v)
        elif isinstance(value, (list, tuple)):
            for v in value:
                check(v)
        elif isinstance(value, str) and not _WORD.fullmatch(value):
            raise ValueError("a job's settings are ids, numbers, switches and key words only")
    settings = {k: str(v) if isinstance(v, uuid.UUID) else v for k, v in (settings or {}).items()}
    check(settings)
    return json.dumps(settings)


# ── into the queue ───────────────────────────────────────────────────────────

def _lock(conn, owner: Space) -> None:
    """So that two that are added at once are both counted, and the same one is not added twice. The workspace first, always."""
    for key in dict.fromkeys((str(owner), str(owner.person))):
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (work_locks.number("adding a job", key),))


def add(conn, owner, kind: str, document_id: Optional[uuid.UUID] = None, dataset_id: Optional[uuid.UUID] = None, settings: Optional[dict] = None,
        here: bool = False) -> Job:
    """`here`: the caller does the job itself, now, so it does not wait for a worker."""
    about = KINDS[kind]
    values = (owner, kind, document_id, dataset_id, about.lane, about.retries, _plain(settings))
    columns = "workspace_id, kind, document_id, dataset_id, lane, retries, settings"
    if here:
        row = conn.execute(f"INSERT INTO jobs ({columns}, status, attempt, started_at, lease_until) VALUES (%s, %s, %s, %s, %s, %s, %s, 'running', 1, "
                           "clock_timestamp(), clock_timestamp() + make_interval(secs => %s)) RETURNING id, attempt", (*values, LEASE_S)).fetchone()
    else:
        _lock(conn, owner)
        if conn.execute("SELECT ast_my_waiting_jobs(%s)", (about.lane,)).fetchone()[0] >= MAX_WAITING:       # of this person, in every workspace
            raise TooMany(about.too_many)
        row = conn.execute(f"INSERT INTO jobs ({columns}) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id, attempt", values).fetchone()
    return Job(row[0], owner, kind, document_id, row[1], dataset_id, settings or {})


def start(owner, kind: str, dataset_id: Optional[uuid.UUID] = None, settings: Optional[dict] = None) -> tuple[uuid.UUID, bool]:
    """One that waits or runs already is not started twice: its id is returned, and False."""
    with database.transaction(owner) as conn:
        _lock(conn, owner)
        # One whose worker is gone and that is not started again: over, although no worker has looked after it yet.
        conn.execute("UPDATE jobs SET status = 'interrupted', ended_at = clock_timestamp(), lease_until = NULL WHERE workspace_id = %s AND kind = %s "
                     "AND status = 'running' AND lease_until < clock_timestamp() AND crashes >= retries AND document_id IS NULL", (owner, kind))
        row = conn.execute("SELECT id FROM jobs WHERE workspace_id = %s AND kind = %s AND dataset_id IS NOT DISTINCT FROM %s AND settings = %s::jsonb "
                           "AND status IN ('waiting', 'running')", (owner, kind, dataset_id, _plain(settings))).fetchone()
        if row:
            return row[0], False
        job = add(conn, owner, kind, dataset_id=dataset_id, settings=settings)
    wake_workers()
    return job.id, True


def is_open(conn, owner, document_id: uuid.UUID) -> bool:
    return conn.execute("SELECT EXISTS (SELECT 1 FROM jobs WHERE document_id = %s AND workspace_id = %s AND kind = %s AND status IN ('waiting', 'running'))",
                        (document_id, str(owner), INDEX)).fetchone()[0]


def wake_workers() -> None:
    """After the transaction. A worker that misses this looks by itself every few seconds."""
    work_locks.send(do="job")


# ── for a worker ─────────────────────────────────────────────────────────────

def take(lane: str = SHORT) -> Optional[Job]:
    with database.transaction() as conn:
        row = conn.execute("SELECT job, workspace, person, member_role, job_kind, document, number, dataset, job_settings FROM ast_take_job(%s, %s, %s)",
                           (LEASE_S, lane, list(KINDS))).fetchone()
    return Job(row[0], Space(row[1], Person(row[2]), row[3]), *row[4:]) if row else None


_OURS = " WHERE id = %s AND workspace_id = %s AND attempt = %s AND status = 'running'"


def renew(job: Job, stage: Optional[str] = None, done: Optional[int] = None, total: Optional[int] = None) -> bool:
    with database.transaction(job.owner) as conn:
        return conn.execute("UPDATE jobs SET lease_until = clock_timestamp() + make_interval(secs => %s), stage = %s, stage_done = %s, stage_total = %s" + _OURS,
                            (LEASE_S, stage, done, total, job.id, job.owner, job.attempt)).rowcount == 1


def waited(job: Job) -> int:
    """For how many seconds it waited to be started, once it was."""
    with database.transaction(job.owner) as conn:
        row = conn.execute("SELECT extract(epoch FROM started_at - created_at)::int FROM jobs WHERE id = %s AND workspace_id = %s", (job.id, str(job.owner))).fetchone()
    return max(row[0] or 0, 0) if row else 0


def is_ours(conn, job: Job) -> bool:
    """In a transaction that saves a part of the result: it stays this attempt's until that is over."""
    return conn.execute("SELECT 1 FROM jobs" + _OURS + " FOR UPDATE", (job.id, job.owner, job.attempt)).fetchone() is not None


def put_back(job: Job, seconds: float = 0) -> bool:
    """It waits again and is not taken for so many seconds. This is not counted as a crash."""
    with database.transaction(job.owner) as conn:
        done = conn.execute("UPDATE jobs SET status = 'waiting', lease_until = NULL, stage = NULL, stage_done = NULL, stage_total = NULL, "
                            "not_before = clock_timestamp() + make_interval(secs => %s)" + _OURS, (seconds, job.id, job.owner, job.attempt)).rowcount == 1
    return done


def end(conn, job: Job, status: str, response: Optional[bytes] = None, result_id: Optional[uuid.UUID] = None) -> bool:
    """`response`: what it answers, or `result_id`: the saved report that holds it."""
    if conn.execute("UPDATE jobs SET status = %s, ended_at = clock_timestamp(), lease_until = NULL" + _OURS,
                    (status, job.id, job.owner, job.attempt)).rowcount != 1:
        return False
    if response is not None or result_id is not None:
        conn.execute("INSERT INTO job_results (job_id, workspace_id, response, result_id) VALUES (%s, %s, %s, %s)", (job.id, job.owner, response, result_id))
    return True


# ── for its user ─────────────────────────────────────────────────────────────

_MINE = " AND (created_by = ast_current_user() OR ast_workspace_role() = 'owner')"      # not a job that a colleague started


def cancel(conn, owner, document_id: uuid.UUID) -> bool:
    """The job of a document; the caller changes the document's record with it."""
    return conn.execute("UPDATE jobs SET status = 'cancelled', ended_at = clock_timestamp(), lease_until = NULL "
                        "WHERE document_id = %s AND workspace_id = %s AND status IN ('waiting', 'running')" + _MINE, (document_id, str(owner))).rowcount == 1


def cancel_job(owner, job_id) -> bool:
    """False when it is over, or is saving its result just now."""
    with database.transaction(owner) as conn:
        return conn.execute("UPDATE jobs SET status = 'cancelled', ended_at = clock_timestamp(), lease_until = NULL WHERE id = %s AND workspace_id = %s "
                            "AND document_id IS NULL AND status IN ('waiting', 'running') AND stage IS DISTINCT FROM %s" + _MINE, (job_id, str(owner), FINISHING)).rowcount == 1


_SECONDS = "extract(epoch FROM coalesce(j.ended_at, clock_timestamp()) - CASE WHEN j.status = 'waiting' THEN j.created_at ELSE coalesce(j.started_at, j.created_at) END)::float8"


def _before(conn, status: str, job_id) -> Optional[int]:
    return conn.execute("SELECT ast_jobs_before(%s)", (job_id,)).fetchone()[0] if status == "waiting" else None


def of_document(owner, document_id: uuid.UUID) -> Optional[State]:
    """The latest job of this document. One whose worker is gone is shown as waiting: that is what becomes of it."""
    with database.transaction(owner) as conn:
        row = conn.execute("SELECT j.id, CASE WHEN j.status = 'running' AND j.lease_until < clock_timestamp() THEN 'waiting' ELSE j.status END, "
                           f"j.stage, j.stage_done, j.stage_total, {_SECONDS} FROM jobs j WHERE j.document_id = %s AND j.workspace_id = %s AND j.kind = %s "
                           "ORDER BY j.created_at DESC, j.id LIMIT 1", (document_id, str(owner), INDEX)).fetchone()
        if row is None:
            return None
        before = _before(conn, row[1], row[0])
    return State(*row[1:5], elapsed=round(max(row[5], 0), 1), before=before)


# One whose worker is gone is shown as what becomes of it: started again, or interrupted.
_FOUND = ("SELECT j.id, j.kind, j.dataset_id, CASE WHEN j.status = 'running' AND j.lease_until < clock_timestamp() "
          "THEN CASE WHEN j.crashes < j.retries THEN 'waiting' ELSE 'interrupted' END ELSE j.status END, "
          f"j.stage, j.stage_done, j.stage_total, {_SECONDS}, j.ended_at, a.response, a.result_id "
          "FROM jobs j LEFT JOIN job_results a ON a.job_id = j.id AND a.workspace_id = j.workspace_id WHERE j.workspace_id = %s AND j.document_id IS NULL")


def _found(conn, row) -> Found:
    return Found(*row[:3], State(*row[3:7], elapsed=round(max(row[7], 0), 1), before=_before(conn, row[3], row[0])), *row[8:])


def get(owner, job_id) -> Optional[Found]:
    """None for an id that never existed, for somebody else's and for something that is no id at all."""
    try:
        wanted = uuid.UUID(str(job_id))
    except ValueError:
        return None
    with database.transaction(owner) as conn:
        row = conn.execute(_FOUND + " AND j.id = %s", (str(owner), wanted)).fetchone()
        return _found(conn, row) if row else None


def latest(owner, dataset_id: uuid.UUID) -> list[Found]:
    """The last job of each kind about this dataset."""
    with database.transaction(owner) as conn:
        rows = conn.execute(_FOUND.replace("SELECT ", "SELECT DISTINCT ON (j.kind) ", 1) + " AND j.dataset_id = %s ORDER BY j.kind, j.created_at DESC, j.id",
                            (str(owner), dataset_id)).fetchall()
        return [_found(conn, r) for r in rows]


def worker_is_running() -> bool:
    """Every worker holds a shared lock as long as it lives; one that was killed loses it at once."""
    number = work_locks.number(*WORKER) & (2 ** 64 - 1)
    with database.transaction() as conn:
        return conn.execute("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted AND objsubid = 1 AND classid::bigint = %s "
                            "AND objid::bigint = %s AND database = (SELECT oid FROM pg_database WHERE datname = current_database()))",
                            (number >> 32, number & 0xFFFFFFFF)).fetchone()[0]
