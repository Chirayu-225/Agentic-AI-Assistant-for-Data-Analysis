"""
lease.py - keeps a running job (storage/job_queue.py) for the process that does it.

    with Lease(job) as lease:           renewed in the background until the block ends
        lease.stage("embedding", 64, 640)      where the job is, for the page. Raises IndexingAbandoned when the job is not ours any more
        lease.confirm()                        asks the database now; raises Lost

A job stops being ours when its user cancels it, when it is deleted with its document, and when this process was out of reach for
so long that another worker has it.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from rag.index_deadline import IndexingAbandoned
from storage import database, job_queue

SAY_EVERY_S = 1.0                   # within one stage the count is written at most this often


class Lost(Exception):
    """This attempt does not count any more, so nothing may be recorded for it."""


class Lease:
    def __init__(self, job: job_queue.Job):
        self.job, self.lost = job, False
        self._at: tuple = (None, None, None)
        self._said = 0.0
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

    def confirm(self) -> None:
        self.lost = self.lost or not job_queue.renew(self.job, *self._at)
        if self.lost:
            raise Lost()
