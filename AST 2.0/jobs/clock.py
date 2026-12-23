"""
clock.py - the clock of a worker: once a minute it looks for work that is due (storage/schedules.py), for newer data that is late and
for drafts of a brief that nobody approved in 14 days.

Any number of workers may do this at the same moment: each schedule is taken by one of them, and an alert is recorded once.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone

from storage import brief_rows, database, job_queue, schedules

EVERY_S = 60.0


def look(now: datetime | None = None) -> tuple[int, int]:
    """(jobs that were added, alerts that are new). Never raises."""
    now = now or datetime.now(timezone.utc)
    try:
        added, late = schedules.run_due(now), schedules.note_late(now.astimezone().date())
        brief_rows.end_old(now)
    except database.DatabaseUnavailable:
        return 0, 0
    except Exception as e:  # noqa: BLE001 - the next minute tries again
        print(f"[clock] could not look for what is due: {type(e).__name__}", flush=True)
        return 0, 0
    if added:
        job_queue.wake_workers()
    if added or late:
        print(f"[clock] {added} due, {late} late", flush=True)
    return added, late


def start(ending: threading.Event) -> None:
    def run() -> None:
        while not ending.is_set():
            look()
            ending.wait(EVERY_S)
    threading.Thread(target=run, name="clock", daemon=True).start()
