"""
administration.py - the figures of the page Service, for an account marked with python -m auth.make_admin.

    processes, days, people, jobs, database_bytes       each asks the database as this person, and the database decides
    set_limit, pause                                    the two things an administrator can change

Totals, emails and counts only: never a file name, a question, an answer, a content or the name of a workspace.
"""
from __future__ import annotations

import contextlib
import uuid
from datetime import datetime
from typing import Optional

import psycopg

from auth import usage
from storage import database
from storage.space import Person

PAGE = 25


class NotAdministrator(Exception):
    def __init__(self):
        super().__init__("Only an administrator can see this.")


@contextlib.contextmanager
def _asking(person: Person):
    try:
        with database.transaction(person) as conn:
            yield conn
    except psycopg.errors.InsufficientPrivilege:
        raise NotAdministrator() from None


def _at(t: Optional[datetime]) -> Optional[str]:
    return t.isoformat(timespec="seconds") if t else None


def processes(person: Person) -> list[dict]:
    with _asking(person) as conn:
        rows = conn.execute("SELECT kind, started, main, backup FROM ast_admin_processes()").fetchall()
    return [{"kind": k, "started": _at(s), "main": m, "backup": b} for k, s, m, b in rows]


def database_bytes(person: Person) -> int:
    with _asking(person) as conn:
        return conn.execute("SELECT ast_admin_database_bytes()").fetchone()[0]


def days(person: Person, many: int = 30) -> list[dict]:
    """The newest first; a day on which nothing happened is not listed."""
    out: dict = {}
    with _asking(person) as conn:
        for day, what, number in conn.execute("SELECT day, what, number FROM ast_admin_days(%s)", (many,)).fetchall():
            out.setdefault(day, {})[what] = number
    names = {"ai_calls": "aiCalls", "backup": "backup", "backup_failed": "backupFailed", "questions": "questions", "failures": "failures",
             "refused": "refused", "jobs": "jobs", "jobs_failed": "jobsFailed"}
    return [{"day": d.isoformat(), **{name: n.get(what, 0) for what, name in names.items()},
             "waitSeconds": round(n["waited_s"] / n["jobs"], 1) if n.get("jobs") and "waited_s" in n else None} for d, n in sorted(out.items(), reverse=True)]


def people(person: Person, search: str, page: int) -> tuple[list[dict], int]:
    """(one page, how many there are)"""
    with _asking(person) as conn:
        rows = conn.execute("SELECT person, email, last_seen, calls, call_limit, items, is_admin, paused, together FROM ast_admin_people(%s, %s, %s)",
                            (search.strip(), (page - 1) * PAGE, PAGE)).fetchall()
    default = usage.default_limit()
    return [{"id": str(i), "email": e, "lastSeen": _at(seen), "aiCalls": calls, "limit": default if limit is None else limit, "ownLimit": limit is not None,
             "items": items, "admin": admin, "paused": paused} for i, e, seen, calls, limit, items, admin, paused, _ in rows], rows[0][-1] if rows else 0


class NotDone(Exception):
    """str(e) is for the administrator. Nothing was changed."""


_WHY = {"unknown": "There is no such account.", "yourself": "You cannot pause your own account.", "limit": "Give a whole number from 0 to 1,000,000."}


def _act(person: Person, sql: str, *args) -> None:
    with _asking(person) as conn:
        how = conn.execute(sql, args).fetchone()[0]
    if how != "done":
        raise NotDone(_WHY[how])


def set_limit(person: Person, whom: uuid.UUID, limit: Optional[int]) -> None:
    """None: the usual limit again."""
    _act(person, "SELECT ast_admin_set_limit(%s, %s)", whom, limit)


def pause(person: Person, whom: uuid.UUID, paused: bool) -> None:
    """Paused: their requests are refused, and their waiting and running jobs are cancelled. Nothing is deleted."""
    _act(person, "SELECT ast_admin_pause(%s, %s)", whom, paused)


def jobs(person: Person, many: int = 50) -> list[dict]:
    with _asking(person) as conn:
        rows = conn.execute("SELECT kind, status, created_at, started_at, ended_at, attempt FROM ast_admin_jobs(%s)", (many,)).fetchall()
    return [{"kind": k, "status": s, "createdAt": _at(c), "startedAt": _at(b), "endedAt": _at(e), "attempt": n} for k, s, c, b, e, n in rows]
