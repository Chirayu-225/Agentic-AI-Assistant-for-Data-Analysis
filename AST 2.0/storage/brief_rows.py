"""
brief_rows.py - the rows of weekly briefs (migration 0037). What may happen to one is decided by the functions of the database.

    list_all(space), get(space, id)                 a viewer gets the approved ones only
    add(space, week, facts, lines, ..., again)      a new draft. None: the week has one, or this person may not
    write(space, brief, lines)                      the text of a draft, for the version that was shown
    decide(space, id, sha, approve)                 done, changed, data, decided, expired, none or "not allowed". Only a person's own request calls it
    to_make(conn, space)                            the week whose draft waited for newer data
    end_old(now), erase(space, id), count_with(space, dataset ids)
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from storage import database, job_queue
from storage.feeds import as_id

DRAFT, APPROVED = "draft", "approved"
LISTED = 60
MOST_CALLS = 4                          # one by itself and three when a person asks (ast_note_brief_call)
DAYS = 14                               # so long a draft waits for somebody (ast_decide_brief, ast_end_briefs)


@dataclass(frozen=True)
class Brief:
    id: uuid.UUID
    week: date
    revision: int
    state: str
    sha256: str
    created_at: datetime
    decided_by: Optional[uuid.UUID]
    decided_at: Optional[datetime]
    facts: dict = field(default_factory=dict)
    lines: list = field(default_factory=list)
    writers: dict = field(default_factory=dict)         # {number in the text: person or None}
    calls: int = 0                                      # to the AI, for this brief
    current: bool = True                                # of a draft: nothing it was computed from has changed


@dataclass(frozen=True)
class Source:
    feed_id: uuid.UUID
    dataset_id: uuid.UUID
    version_id: uuid.UUID
    complete_to: date


_COLUMNS = "id, week_start, revision, state, sha256, created_at, decided_by, decided_at"


def week_of(moment: datetime, zone: str) -> date:
    """The Monday of the last week that was over at this moment, in this time zone."""
    today = moment.astimezone(ZoneInfo(zone)).date()
    return today - timedelta(days=today.weekday() + 7)


def list_all(space) -> list[Brief]:
    with database.transaction(space) as conn:
        return [Brief(*r) for r in conn.execute(f"SELECT {_COLUMNS} FROM briefs WHERE workspace_id = %s ORDER BY week_start DESC, revision DESC LIMIT %s", (str(space), LISTED)).fetchall()]


def get(space, brief_id) -> Optional[Brief]:
    wanted = as_id(brief_id)
    if wanted is None:
        return None
    with database.transaction(space) as conn:
        row = conn.execute(f"SELECT {_COLUMNS}, facts, lines, ai_calls FROM briefs WHERE id = %s AND workspace_id = %s", (wanted, str(space))).fetchone()
        if row is None:
            return None
        writers = dict(conn.execute("SELECT no, user_id FROM brief_writers WHERE brief_id = %s AND workspace_id = %s", (wanted, str(space))).fetchall())
        current = row[3] != DRAFT or conn.execute("SELECT ast_brief_is_current(%s)", (wanted,)).fetchone()[0]
    return Brief(*row[:8], facts=json.loads(row[8]), lines=json.loads(row[9]), writers=writers, calls=row[10], current=current)


def has_one(space, week: date) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT EXISTS (SELECT 1 FROM briefs WHERE workspace_id = %s AND week_start = %s)", (str(space), week)).fetchone()[0]


def fresh_draft(space, week: date) -> bool:
    """Whether this week has a draft that nothing has changed for since."""
    with database.transaction(space) as conn:
        return bool(conn.execute("SELECT bool_or(ast_brief_is_current(id)) FROM briefs WHERE workspace_id = %s AND week_start = %s AND state = 'draft'", (str(space), week)).fetchone()[0])


def making(space) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT EXISTS (SELECT 1 FROM jobs WHERE workspace_id = %s AND kind = %s AND status IN ('waiting', 'running'))", (str(space), job_queue.BRIEF)).fetchone()[0]


def add(space, week: date, facts: dict, lines: list, metric_versions: list, sources: list[Source], again: bool) -> Optional[uuid.UUID]:
    told = json.dumps([{"feed_id": str(s.feed_id), "dataset_id": str(s.dataset_id), "version_id": str(s.version_id), "complete_to": s.complete_to.isoformat()} for s in sources])
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_add_brief(%s, %s, %s, %s::uuid[], %s::json, %s)", (week, _text(facts), _text(lines), [str(v) for v in metric_versions], told, again)).fetchone()[0]


def _text(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def writer_no(space, brief_id) -> int:
    """The number of this person in the text of this draft."""
    with database.transaction(space) as conn:
        conn.execute("SELECT 1 FROM briefs WHERE id = %s AND workspace_id = %s FOR UPDATE", (brief_id, str(space)))
        row = conn.execute("SELECT no FROM brief_writers WHERE brief_id = %s AND user_id = ast_current_user()", (brief_id,)).fetchone()
        return row[0] if row else conn.execute("INSERT INTO brief_writers (brief_id, workspace_id, no) SELECT %s, %s, 1 + coalesce(max(no), 0) FROM brief_writers WHERE brief_id = %s RETURNING no",
                                               (brief_id, str(space), brief_id)).fetchone()[0]


def write(space, brief_id, seen: str, lines: list) -> bool:
    """False: somebody changed or decided it since."""
    with database.transaction(space) as conn:
        return conn.execute("UPDATE briefs SET lines = %s WHERE id = %s AND workspace_id = %s AND state = 'draft' AND sha256 = %s", (_text(lines), brief_id, str(space), seen)).rowcount == 1


def note_call(space, brief_id, by_hand: bool) -> bool:
    """Written down before the AI is asked. False: it may not be asked (again) for this brief."""
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_note_brief_call(%s, %s)", (brief_id, by_hand)).fetchone()[0]


def datasets_of(space, brief_id) -> list:
    with database.transaction(space) as conn:
        return [r[0] for r in conn.execute("SELECT DISTINCT dataset_id FROM brief_sources WHERE brief_id = %s AND workspace_id = %s", (brief_id, str(space))).fetchall()]


def decide(space, brief_id, seen: str, approve: bool) -> str:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_decide_brief(%s, %s, %s)", (brief_id, seen, approve)).fetchone()[0]


def to_make(conn, space) -> Optional[date]:
    """The week of the last time the schedule was due, when it has no brief yet. A new Monday starts a new week."""
    row = conn.execute("SELECT last_due, time_zone FROM schedules WHERE workspace_id = %s AND kind = 'brief' AND enabled AND last_due IS NOT NULL", (str(space),)).fetchone()
    week = row and week_of(*row)
    return week if week and not conn.execute("SELECT EXISTS (SELECT 1 FROM briefs WHERE workspace_id = %s AND week_start = %s)", (str(space), week)).fetchone()[0] else None


def end_old(now: datetime) -> int:
    with database.transaction() as conn:
        return conn.execute("SELECT ast_end_briefs(%s)", (now,)).fetchone()[0]


def erase(space, brief_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_erase_brief(%s)", (brief_id,)).fetchone()[0]


def count_with(space, dataset_ids: list) -> int:
    with database.transaction(space) as conn:
        return conn.execute("SELECT count(DISTINCT brief_id) FROM brief_sources WHERE workspace_id = %s AND dataset_id = ANY(%s::uuid[])", (str(space), [str(i) for i in dataset_ids])).fetchone()[0]
