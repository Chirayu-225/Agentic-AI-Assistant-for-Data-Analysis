"""
usage.py - how many model calls each user made today, and the limit on them (table usage_daily).

    refusal = usage.take(user_id, day, cap)  counts one call, or returns the sentence that says why not; raises AllUsed when
                                             the calls of all users together have reached the cap
    usage.give_back(user_id, day)            the call was not answered, so it does not count
    usage.today(conn, user_id)               (calls, limit) for the Account page
    usage.take_model(day, model, cap)        counts one call that is about to go to this model; False when it has none left today
    usage.give_back_model(day, model)        the model turned it down without answering

Counting and checking the limit are one statement. PostgreSQL locks the user's row for it, so calls that arrive together
wait for each other and none of them can pass the limit, however many processes the app runs in.

The limit is users.daily_call_limit (python -m auth.set_limit), or LLM_USER_DAILY_LIMIT when that is empty.
A day is a UTC day. The calls of all users together are one row for each day (usage_all), changed in the same transaction:
first the user's row, then that one, always in this order, so two calls never wait for each other for ever. The transaction has
ended before a model is asked. How high the cap is, and its sentence: llm/llm_provider.py.

The provider counts each model by itself, so usage_models does too: what was sent to a model, whoever asked and whether or not it
answered. It is counted in a transaction of its own, right before the call.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timezone
from typing import Callable, Optional

from storage import database
from storage.space import only_person

DEFAULT = 100


class AllUsed(Exception):
    """All users together have made as many calls today as are allowed. Nothing was counted."""


def default_limit() -> Optional[int]:
    """None: no limit (LLM_USER_DAILY_LIMIT=0). An unreadable setting counts as not set."""
    try:
        limit = int(os.environ.get("LLM_USER_DAILY_LIMIT", "").strip() or DEFAULT)
    except ValueError:
        return DEFAULT
    return None if limit == 0 else limit if limit > 0 else DEFAULT


def utc_day() -> date:
    return datetime.now(timezone.utc).date()


def limit_reached(limit: int) -> str:
    if limit == 0:
        return "AI calls are switched off for your account."
    if limit == 1:
        return "You have used today's 1 AI call. It resets at 00:00 UTC (05:30 IST)."
    return f"You have used today's {limit} AI calls. They reset at 00:00 UTC (05:30 IST)."


BEING_DELETED = "This account or team is being deleted, so no AI call was made."


def take(person, day, cap: int = 0, before: Callable[[], dict] = dict, workspace: Optional[str] = None) -> Optional[str]:
    """Counts one call, for the user and for everybody. A sentence instead when the user has none left; then nothing was counted.
    Nor is it when the account or the `workspace` is marked to be deleted: the mark is there before any process is told to stop its work.
    `cap` 0: no cap for everybody. `before()` is what was counted today outside the database, asked for once a day."""
    default = default_limit()
    with database.transaction(person) as conn:
        counted = conn.execute("""
            INSERT INTO usage_daily AS used (user_id, day, calls)
            SELECT id, %(day)s, 1 FROM users WHERE id = %(user)s AND paused_at IS NULL AND NOT erasing
                AND (%(place)s::uuid IS NULL OR EXISTS (SELECT 1 FROM workspaces w WHERE w.id = %(place)s::uuid AND NOT w.erasing)) AND coalesce(daily_call_limit, %(default)s::int, 1) > 0
            ON CONFLICT (user_id, day) DO UPDATE SET calls = used.calls + 1
                WHERE used.calls < coalesce((SELECT daily_call_limit FROM users WHERE id = %(user)s), %(default)s::int, 2147483647)
            RETURNING calls""", {"user": str(only_person(person)), "day": day, "default": default, "place": workspace}).fetchone()
        if counted:
            _take_for_all(conn, day, cap, before)       # raises AllUsed, which also takes the user's own count back
            return None
        row = conn.execute("""SELECT coalesce(daily_call_limit, %s::int), paused_at IS NOT NULL,
            erasing OR (%s::uuid IS NOT NULL AND NOT EXISTS (SELECT 1 FROM workspaces w WHERE w.id = %s::uuid AND NOT w.erasing)) FROM users WHERE id = %s""",
                           (default, workspace, workspace, str(person))).fetchone()
    if row is None or row[2]:
        return BEING_DELETED
    if row[1]:
        return "Your account was paused by an administrator, so no AI call was made."
    return limit_reached(row[0] if row[0] is not None else 0)


def _take_for_all(conn, day, cap: int, before) -> None:
    def one_more():
        return conn.execute("UPDATE usage_all SET calls = calls + 1 WHERE day = %s AND (%s = 0 OR calls < %s) RETURNING calls", (day, cap, cap)).fetchone()
    if one_more():
        return
    if not conn.execute("SELECT 1 FROM usage_all WHERE day = %s", (day,)).fetchone():
        start = before()
        conn.execute("INSERT INTO usage_all (day, calls, fallback_calls, fallback_failures) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                     (day, start.get("calls", 0), start.get("fallbackCalls", 0), start.get("fallbackFailures", 0)))
    if one_more():                      # also when another call has made the row since the first look: that is not a full day
        return
    raise AllUsed


def give_back(person, day) -> None:
    """For the day the call was counted on, which may be yesterday by now."""
    with database.transaction(person) as conn:
        conn.execute("UPDATE usage_daily SET calls = calls - 1 WHERE user_id = %s AND day = %s AND calls > 0", (str(only_person(person)), day))
        conn.execute("UPDATE usage_all SET calls = calls - 1 WHERE day = %s AND calls > 0", (day,))


def take_model(day, model: str, cap: int = 0, before: Callable[[], int] = int) -> bool:
    """`cap` 0: only counted. `before()` is what was counted today outside the database, asked for once a day."""
    with database.transaction() as conn:
        def one_more():
            return conn.execute("UPDATE usage_models SET calls = calls + 1 WHERE day = %s AND model = %s AND (%s = 0 OR calls < %s) RETURNING calls", (day, model, cap, cap)).fetchone()
        if one_more():
            return True
        conn.execute("INSERT INTO usage_models (day, model, calls) SELECT %(day)s, %(model)s, %(start)s WHERE NOT EXISTS (SELECT 1 FROM usage_models WHERE day = %(day)s AND model = %(model)s) "
                     "ON CONFLICT DO NOTHING", {"day": day, "model": model, "start": before()})
        return one_more() is not None


def give_back_model(day, model: str) -> None:
    with database.transaction() as conn:
        conn.execute("UPDATE usage_models SET calls = calls - 1 WHERE day = %s AND model = %s AND calls > 0", (day, model))


def models_today(day) -> dict[str, int]:
    with database.transaction() as conn:
        return dict(conn.execute("SELECT model, calls FROM usage_models WHERE day = %s ORDER BY model", (day,)).fetchall())


def note_backup(day, answered: bool) -> None:
    """The backup provider was asked: it answered, or it failed."""
    column = "fallback_calls" if answered else "fallback_failures"
    with database.transaction() as conn:
        conn.execute(f"UPDATE usage_all SET {column} = {column} + 1 WHERE day = %s", (day,))


def all_today(day) -> dict:
    """Of all users together, for the administrator."""
    with database.transaction() as conn:
        row = conn.execute("SELECT calls, fallback_calls, fallback_failures FROM usage_all WHERE day = %s", (day,)).fetchone()
    return dict(zip(("calls", "fallbackCalls", "fallbackFailures"), row or (0, 0, 0)))


def today(conn, user_id) -> tuple[int, Optional[int]]:
    """(calls made today, limit or None). In a transaction of this user."""
    calls, limit = conn.execute("""
        SELECT coalesce((SELECT calls FROM usage_daily WHERE user_id = u.id AND day = %s), 0), coalesce(u.daily_call_limit, %s::int)
        FROM users u WHERE u.id = %s""", (utc_day(), default_limit(), user_id)).fetchone()
    return calls, limit
