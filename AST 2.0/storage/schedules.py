"""
schedules.py - the rows of work that comes back by itself (migration 0034). Only an owner switches one on, and it works for that owner.

    list_all(space), get(space, id), of(space, kind, feed)
    put(space, kind, feed, weekday, time, zone, enabled)      makes or changes it. Raises Refused
    link_of, tried, is_theirs                                 for the job that reads a shared sheet (jobs/fetch_job.py)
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
    has_link: bool
    last_try: Optional[datetime]
    last_state: Optional[str]                       # new, same, held, failed
    last_said: str


_READ = "SELECT id, kind, feed_id, weekday, at_time, time_zone, enabled, run_as, next_due, last_due, stopped, link IS NOT NULL, last_try, last_state, last_said FROM schedules WHERE workspace_id = %s"


def list_all(space) -> list[Schedule]:
    with database.transaction(space) as conn:
        return [Schedule(*r) for r in conn.execute(_READ + " ORDER BY kind, id", (str(space),)).fetchall()]


def get(space, schedule_id) -> Optional[Schedule]:
    wanted = as_id(schedule_id)
    return next((s for s in list_all(space) if s.id == wanted), None) if wanted else None


def of(space, kind: str, feed_id=None) -> Optional[Schedule]:
    return next((s for s in list_all(space) if s.kind == kind and s.feed_id == feed_id), None)


def put(space, kind: str, feed_id, weekday: Optional[int], at: time, zone: str, enabled: bool, link: Optional[str] = None) -> Schedule:
    """`link`: of a shared sheet. None keeps the one that is there."""
    if space.role != "owner":
        raise Refused("Only an owner can switch this on or off.")
    with database.transaction(space) as conn:
        if not conn.execute("SELECT 1 FROM pg_timezone_names WHERE name = %s", (zone,)).fetchone():
            raise Refused("This time zone is not known.")
        conn.execute("INSERT INTO schedules (workspace_id, kind, feed_id, weekday, at_time, time_zone, enabled, link) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                     "ON CONFLICT (workspace_id, kind, coalesce(feed_id, workspace_id)) DO UPDATE SET weekday = EXCLUDED.weekday, at_time = EXCLUDED.at_time, time_zone = EXCLUDED.time_zone, "
                     "enabled = EXCLUDED.enabled, link = coalesce(EXCLUDED.link, schedules.link)", (str(space), kind, feed_id, weekday, at, zone, enabled, link))
        row = conn.execute(_READ + " AND kind = %s AND feed_id IS NOT DISTINCT FROM %s", (str(space), kind, feed_id)).fetchone()
    return Schedule(*row)


# ── a shared sheet ───────────────────────────────────────────────────────────

def link_of(space, schedule_id) -> Optional[str]:
    with database.transaction(space) as conn:
        row = conn.execute("SELECT link FROM schedules WHERE id = %s AND workspace_id = %s", (as_id(schedule_id), str(space))).fetchone()
    return row[0] if row else None


def is_theirs(space, schedule_id) -> bool:
    """Whether it is switched on for the person of this space, who is an owner at this moment."""
    with database.transaction(space) as conn:
        return conn.execute("SELECT 1 FROM schedules WHERE id = %s AND workspace_id = %s AND enabled AND run_as = ast_current_user() AND ast_workspace_role() = 'owner'",
                            (as_id(schedule_id), str(space))).fetchone() is not None


def tried(space, schedule_id, state: str, said: str) -> None:
    with database.transaction(space) as conn:
        conn.execute("UPDATE schedules SET last_try = clock_timestamp(), last_state = %s, last_said = %s WHERE id = %s AND workspace_id = %s", (state, said[:400], as_id(schedule_id), str(space)))


# ── for a worker ─────────────────────────────────────────────────────────────

def run_due(now: datetime) -> int:
    with database.transaction() as conn:
        return conn.execute("SELECT ast_run_due(%s)", (now,)).fetchone()[0]


def note_late(today: date) -> int:
    with database.transaction() as conn:
        return conn.execute("SELECT ast_note_late(%s)", (today,)).fetchone()[0]
