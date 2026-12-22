"""
lease.py - keeps a running job (storage/job_queue.py) for the process that does it.

    with Lease(job) as lease:           renewed in the background until the block ends
        lease.stage("embedding", 64, 640)      where the job is, for the page. Raises IndexingAbandoned when the job is not ours any more
        lease.confirm()                        asks the database now; raises Lost
        lease.before_ai_call()                 the same before each AI call, and counts it. Refuses the call
        lease.finishing()                      the same before saving: from here on the job cannot be cancelled

A job stops being ours when its user cancels it, when it is deleted with its document, and when this process was out of reach for
so long that another worker has it.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from llm import llm_provider
from rag.index_deadline import IndexingAbandoned
from storage import database, in_use, job_queue, versions

SAY_EVERY_S = 1.0                   # within one stage the count is written at most this often


class Lost(versions.Refused):
    """This attempt does not count any more, so nothing may be recorded for it."""


class Lease:
    def __init__(self, job: job_queue.Job):
        self.job, self.lost = job, False
        self._at: tuple = (None, None, None)
        self._said = 0.0
        self.ai_calls = 0               # asked for so far
        self.saving = False
        self._ended = threading.Event()
        self._lock = threading.Lock()

    def __enter__(self) -> "Lease":
        threading.Thread(target=self._keep, name="job-lease", daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self._ended.set()

    def _keep(self) -> None:
        while not self._ended.wait(job_queue.RENEW_S) and not self.lost:
            self._renew()

    def _renew(self) -> None:
        with self._lock:
            if self._ended.is_set():
                return
            self._said = time.monotonic()
            try:
                self.lost = self.lost or not job_queue.renew(self.job, *self._at)
            except database.DatabaseUnavailable:
                pass                # tried again; when it lasts too long, the job goes to another worker

    def stage(self, stage: str, done: Optional[int] = None, total: Optional[int] = None) -> None:
        moved, self._at = stage != self._at[0], (stage, done, total)
        if moved or time.monotonic() - self._said >= SAY_EVERY_S:
            self._renew()
        if self.lost or self._ended.is_set():
            raise IndexingAbandoned()

    def at(self, stage: str) -> None:
        """Where the job is, said now. Raises Lost."""
        self._at = (stage, None, None)
        self.confirm()

    def before_ai_call(self) -> None:
        """No call for a job that was cancelled, deleted or given up. The services turn the refusal into an answer, which then does
        not count either: finishing() raises Lost."""
        self.ai_calls += 1
        self._at = ("working", self.ai_calls, None)
        try:
            if in_use.is_stopped(self.job.owner):
                raise Lost()
            self.confirm()
        except Lost:
            raise llm_provider.CannotCount("This was stopped.") from None
        except database.DatabaseUnavailable as e:
            raise llm_provider.CannotCount(str(e)) from None

    def finishing(self) -> None:
        in_use.refuse_if_stopped(self.job.owner)
        with self._lock:                # not while an earlier stage is being written
            self._at = (job_queue.FINISHING, None, None)
            self.confirm()
            self.saving = True

    def confirm(self) -> None:
        self.lost = self.lost or not job_queue.renew(self.job, *self._at)
        if self.lost:
            raise Lost()
