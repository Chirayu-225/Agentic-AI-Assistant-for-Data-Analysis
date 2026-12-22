"""
usage.py - how many model calls each user made today, and the limit on them (table usage_daily).

    refusal = usage.take(user_id, day)     counts one call, or returns the sentence that says why not
    usage.give_back(user_id, day)          the call was not answered, so it does not count
    usage.today(conn, user_id)             (calls, limit) for the Account page

Counting and checking the limit are one statement. PostgreSQL locks the user's row for it, so calls that arrive together
wait for each other and none of them can pass the limit, however many processes the app runs in.

The limit is users.daily_call_limit (python -m auth.set_limit), or LLM_USER_DAILY_LIMIT when that is empty.
A day is a UTC day. The cap for all users together is separate: llm/llm_provider.py.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timezone
from typing import Optional

from storage import database

DEFAULT = 100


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


def take(user_id, day) -> Optional[str]:
    """Counts one call. A sentence instead when the user has none left; then nothing was counted."""
    default = default_limit()
    with database.transaction(user_id) as conn:
        counted = conn.execute("""
            INSERT INTO usage_daily AS used (user_id, day, calls)
            SELECT id, %(day)s, 1 FROM users WHERE id = %(user)s AND coalesce(daily_call_limit, %(default)s::int, 1) > 0
            ON CONFLICT (user_id, day) DO UPDATE SET calls = used.calls + 1
                WHERE used.calls < coalesce((SELECT daily_call_limit FROM users WHERE id = %(user)s), %(default)s::int, 2147483647)
            RETURNING calls""", {"user": user_id, "day": day, "default": default}).fetchone()
        if counted:
            return None
        row = conn.execute("SELECT coalesce(daily_call_limit, %s::int) FROM users WHERE id = %s", (default, user_id)).fetchone()
    return limit_reached(row[0] if row and row[0] is not None else 0)


def give_back(user_id, day) -> None:
    """For the day the call was counted on, which may be yesterday by now."""
    with database.transaction(user_id) as conn:
        conn.execute("UPDATE usage_daily SET calls = calls - 1 WHERE user_id = %s AND day = %s AND calls > 0", (user_id, day))


def today(conn, user_id) -> tuple[int, Optional[int]]:
    """(calls made today, limit or None). In a transaction of this user."""
    calls, limit = conn.execute("""
        SELECT coalesce((SELECT calls FROM usage_daily WHERE user_id = u.id AND day = %s), 0), coalesce(u.daily_call_limit, %s::int)
        FROM users u WHERE u.id = %s""", (utc_day(), default_limit(), user_id)).fetchone()
    return calls, limit
