"""
cleaning_work.py - the rows of the cleaning of large files, which a job works out (migration 0046, jobs/cleaning_job.py).

    start(space, dataset id, about, answers)    puts it into the queue. One piece of work for a dataset at a time: the open one is returned
    newest(space, dataset id)                   Work, with the state of its job, or None
    look(space, dataset id, about)              the newest look for exactly this file, version and answers, or None
    of_job(space, job id)
    found(conn, space, id, cards)               what a look found. Older rows of the dataset go
    failed(space, id, words)
"""
from __future__ import annotations

import json
import uuid
from typing import NamedTuple, Optional

from storage import database, job_queue


class Work(NamedTuple):
    id: uuid.UUID
    about: str
    answers: Optional[list]         # None: only a look
    found: Optional[dict]
    problem: str
    job: Optional[uuid.UUID]
    status: str                     # of the job, "" when it is gone


_ROW = ("SELECT w.id, w.about, w.answers, w.found, w.problem, w.job_id, coalesce(CASE WHEN j.status = 'running' AND j.lease_until < clock_timestamp() AND j.crashes >= j.retries "
        "THEN 'interrupted' ELSE j.status END, '') FROM cleaning_work w LEFT JOIN jobs j ON j.id = w.job_id WHERE w.workspace_id = %s ")


def newest(space, dataset_id, conn=None) -> Optional[Work]:
    ask = lambda c: c.execute(_ROW + "AND w.dataset_id = %s ORDER BY w.created_at DESC, w.id LIMIT 1", (str(space), dataset_id)).fetchone()
    if conn is not None:
        row = ask(conn)
    else:
        with database.transaction(space) as c:
            row = ask(c)
    return Work(*row) if row else None


def look(space, dataset_id, about: str) -> Optional[Work]:
    """The newest look that was made for exactly this state of things."""
    with database.transaction(space) as conn:
        row = conn.execute(_ROW + "AND w.dataset_id = %s AND w.about = %s AND w.answers IS NULL ORDER BY w.created_at DESC, w.id LIMIT 1", (str(space), dataset_id, about)).fetchone()
    return Work(*row) if row else None


def is_open(work: Optional[Work]) -> bool:
    return work is not None and work.status in ("waiting", "running")


def start(space, dataset_id, about: str, answers: Optional[list] = None) -> tuple[Work, bool]:
    """-> (the work, whether it is this one). False: something about this dataset is worked on already."""
    with database.transaction(space) as conn:
        conn.execute("SELECT 1 FROM datasets WHERE id = %s AND workspace_id = %s FOR UPDATE", (dataset_id, str(space)))              # two pages at once take turns
        before = newest(space, dataset_id, conn)
        if is_open(before):
            return before, before.about == about and before.answers == answers
        job = job_queue.add(conn, space, job_queue.CLEAN, dataset_id=dataset_id)
        work_id = conn.execute("INSERT INTO cleaning_work (workspace_id, dataset_id, job_id, about, answers) VALUES (%s, %s, %s, %s, %s::jsonb) RETURNING id",
                               (str(space), dataset_id, job.id, about, None if answers is None else json.dumps(answers, ensure_ascii=False))).fetchone()[0]
    job_queue.wake_workers()
    return Work(work_id, about, answers, None, "", job.id, "waiting"), True


def of_job(space, job_id) -> Optional[Work]:
    with database.transaction(space) as conn:
        row = conn.execute(_ROW + "AND w.job_id = %s", (str(space), job_id)).fetchone()
    return Work(*row) if row else None


def found(conn, space, work_id, cards: dict) -> None:
    conn.execute("UPDATE cleaning_work SET found = %s::jsonb WHERE id = %s AND workspace_id = %s", (json.dumps(cards, ensure_ascii=False).replace("\\u0000", ""), work_id, str(space)))


def failed(conn, space, work_id, words: str) -> None:
    conn.execute("UPDATE cleaning_work SET problem = %s WHERE id = %s AND workspace_id = %s", (words[:1000], work_id, str(space)))
