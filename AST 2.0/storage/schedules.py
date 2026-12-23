"""
schedules.py - the rows of work that comes back by itself (migration 0034). Only an owner switches one on, and it works for that owner.

    list_all(space), get(space, id), of(space, kind, feed)
    put(space, kind, feed, weekday, time, zone, enabled)      makes or changes it. Raises Refused
    run_due(now), note_late(today)                            for the clock of a worker
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Optional

from storage import database
from storage.feeds import Refused, as_id

BRIEF, FETCH = "brief", "fetch"
ZONE = "Asia/Kolkata"


@dataclass(frozen=True)
class Schedule:
    id: uuid.UUID
    kind: str
    feed_id: Optional[uuid.UUID]
    weekday: Optional[int]
    at_time: time
    time_zone: str
    enabled: bool
    run_as: Optional[uuid.UUID]
    next_due: Optional[datetime]
    last_due: Optional[datetime]
    stopped: str


_READ = "SELECT id, kind, feed_id, weekday, at_time, time_zone, enabled, run_as, next_due, last_due, stopped FROM schedules WHERE workspace_id = %s"


def list_all(space) -> list[Schedule]:
    with database.transaction(space) as conn:
        return [Schedule(*r) for r in conn.execute(_READ + " ORDER BY kind, id", (str(space),)).fetchall()]


def get(space, schedule_id) -> Optional[Schedule]:
    wanted = as_id(schedule_id)
    return next((s for s in list_all(space) if s.id == wanted), None) if wanted else None


def of(space, kind: str, feed_id=None) -> Optional[Schedule]:
    return next((s for s in list_all(space) if s.kind == kind and s.feed_id == feed_id), None)


def put(space, kind: str, feed_id, weekday: Optional[int], at: time, zone: str, enabled: bool) -> Schedule:
    if space.role != "owner":
        raise Refused("Only an owner can switch this on or off.")
    with database.transaction(space) as conn:
        if not conn.execute("SELECT 1 FROM pg_timezone_names WHERE name = %s", (zone,)).fetchone():
            raise Refused("This time zone is not known.")
        conn.execute("INSERT INTO schedules (workspace_id, kind, feed_id, weekday, at_time, time_zone, enabled) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                     "ON CONFLICT (workspace_id, kind, coalesce(feed_id, workspace_id)) DO UPDATE SET weekday = EXCLUDED.weekday, at_time = EXCLUDED.at_time, time_zone = EXCLUDED.time_zone, "
                     "enabled = EXCLUDED.enabled", (str(space), kind, feed_id, weekday, at, zone, enabled))
        row = conn.execute(_READ + " AND kind = %s AND feed_id IS NOT DISTINCT FROM %s", (str(space), kind, feed_id)).fetchone()
    return Schedule(*row)


# ── for a worker ─────────────────────────────────────────────────────────────

def run_due(now: datetime) -> int:
    with database.transaction() as conn:
        return conn.execute("SELECT ast_run_due(%s)", (now,)).fetchone()[0]


def note_late(today: date) -> int:
    with database.transaction() as conn:
        return conn.execute("SELECT ast_note_late(%s)", (today,)).fetchone()[0]
