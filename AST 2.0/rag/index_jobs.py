"""
index_jobs.py - indexing as a background job: one short request starts it, short requests ask how it is going.

    start(session_id, key, work[, job_id]) -> job id     work(on_stage) -> the result dict; runs on its own thread
    status(session_id, job_id)   -> dict | None  {"status": "running" | "done", "stage", "done", "total", "elapsed", "result"}
    running(session_id, job_id)  -> bool

The job runs the same code under the same 170 s limit as before (index_deadline.py); only the waiting moved out of the
request. A job belongs to the user who started it (session_id is the user's id): for anyone else it does not exist. Asking to index a file
whose job is still running returns that job, so a double click or a page that loads twice does the work once. Jobs live in
this process. The API gives each job the id of its document (storage/documents.py), whose row in the database outlives a
restart: a job that was running then is marked interrupted there, and the page says so.
"""
from __future__ import annotations

import contextvars
import threading
import time
import uuid
from typing import Callable, Optional

KEEP_SECONDS = 600            # how long a finished job can still be asked for
_clock = time.monotonic


class _Job:
    def __init__(self, session_id: str, key: str, job_id: Optional[str] = None):
        self.id, self.session_id, self.key = job_id or uuid.uuid4().hex, session_id, key
        self.started, self.finished = _clock(), None
        self.stage, self.done, self.total = "reading", None, None
        self.result: Optional[dict] = None


_jobs: dict[str, _Job] = {}
_lock = threading.Lock()


def start(session_id: str, key: str, work: Callable[[Callable], dict], job_id: Optional[str] = None) -> str:
    with _lock:
        now = _clock()
        for expired in [i for i, j in _jobs.items() if j.finished is not None and now - j.finished > KEEP_SECONDS]:
            del _jobs[expired]
        for job in _jobs.values():
            if job.session_id == session_id and job.key == key and job.finished is None:
                return job.id
        job = _Job(session_id, key, job_id)
        _jobs[job.id] = job

    def on_stage(stage: str, done: Optional[int] = None, total: Optional[int] = None) -> None:
        with _lock:
            if job.finished is None:          # a run stopped at the limit may still report for a moment
                job.stage, job.done, job.total = stage, done, total

    def run() -> None:
        try:
            result = work(on_stage)
        except BaseException as e:            # work() words its own errors; this is the last resort
            print(f"[rag] an indexing job failed: {type(e).__name__}: {e}", flush=True)
            result = {"success": False, "error": "This document could not be indexed. Please try again."}
        with _lock:
            job.result, job.finished = result, _clock()

    context = contextvars.copy_context()      # keeps the request id on audit records written by the job
    threading.Thread(target=context.run, args=(run,), name="rag-index-job", daemon=True).start()
    return job.id


def forget(session_id: str, job_id: Optional[str] = None) -> None:
    """Drops one job of this user with its result, or all of them."""
    with _lock:
        for found in [i for i, j in _jobs.items() if j.session_id == session_id and job_id in (None, i)]:
            del _jobs[found]


def forget_finished() -> None:
    """Drops every finished job. How its document ended is in the database."""
    with _lock:
        for found in [i for i, j in _jobs.items() if j.finished is not None]:
            del _jobs[found]


def running(session_id: str, job_id: str) -> bool:
    with _lock:
        job = _jobs.get(job_id)
        return job is not None and job.session_id == session_id and job.finished is None


def status(session_id: str, job_id: str) -> Optional[dict]:
    with _lock:
        job = _jobs.get(job_id)
        if job is None or job.session_id != session_id:
            return None
        out = {"status": "running" if job.finished is None else "done", "stage": job.stage,
               "elapsed": round((job.finished if job.finished is not None else _clock()) - job.started, 1)}
        if job.total:
            out.update(done=job.done, total=job.total)
        if job.finished is not None:
            out["result"] = job.result
        return out
