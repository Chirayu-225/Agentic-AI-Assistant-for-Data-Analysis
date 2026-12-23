"""
pulse.py - this process says that it is there, and adds its totals to those of the day (tables processes and service_daily).

    pulse.add("questions")              counted here, in memory; nothing about who or what
    Pulse("backend", providers).start() every few seconds: still here, and the totals since the last time. stop() at the end

The totals of several processes are added up by the database. A process that is killed loses those of its last seconds.
"""
from __future__ import annotations

import collections
import json
import threading
import uuid
from typing import Callable

from storage import database

EVERY_S = 10.0
COUNTED = ("questions", "failures", "refused", "jobs", "jobs_failed", "waited_s")
_counts: collections.Counter = collections.Counter()
_lock = threading.Lock()


def add(what: str, number: int = 1) -> None:
    if what not in COUNTED:
        raise ValueError("not something that is counted")
    with _lock:
        _counts[what] += number


class Pulse:
    def __init__(self, kind: str, providers: Callable[[], tuple[str, str]]):
        self.id, self.kind, self._providers = uuid.uuid4(), kind, providers
        self._ended = threading.Event()

    def start(self) -> "Pulse":
        threading.Thread(target=self._go_on, name="pulse", daemon=True).start()
        return self

    def _go_on(self) -> None:
        while True:
            self.beat()
            if self._ended.wait(EVERY_S):
                return

    def beat(self) -> bool:
        """False without the database: the totals are kept for the next time."""
        with _lock:
            counts = {k: n for k, n in _counts.items() if n}
            _counts.clear()
        try:
            with database.transaction() as conn:
                conn.execute("SELECT ast_process_seen(%s, %s, %s, %s, %s::jsonb)", (self.id, self.kind, *self._providers(), json.dumps(counts)))
            return True
        except Exception as e:          # a figure for the administrator must never disturb the work
            if not isinstance(e, database.DatabaseUnavailable):
                print(f"[pulse] the totals could not be written: {type(e).__name__}", flush=True)
            with _lock:
                _counts.update(counts)
            return False

    def stop(self) -> None:
        self._ended.set()
        if self.beat():
            try:
                with database.transaction() as conn:
                    conn.execute("SELECT ast_process_gone(%s)", (self.id,))
            except database.DatabaseUnavailable:
                pass
