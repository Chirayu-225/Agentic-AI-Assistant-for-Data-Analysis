"""
audit_store.py - the audit entries in Postgres (table audit_entries, functions in storage/migrations/0006).

    put(record)          queues one entry; a background thread writes it. Never waits, never raises
    write_now(record)    writes one entry, or raises. A result for an AI program outside of the app waits for it
    flush(seconds)       waits until everything queued is written (before the app stops, and in tests)
    verify(), counts()   the whole chain recomputed, and how many entries of each kind there are
    mine(...)            the signed-in user's own entries

AN ENTRY HAS TWO PARTS
    body     time, event, request id, path, status, counts, the user's random audit name, the dataset. Kept for good.
    detail   everything else: file name, error text, code excerpt, address hash. It can be erased later. The chain covers only
             the salted SHA-256 of it, so it still holds afterwards.
A field goes to the body only when it is on the list below AND looks like a code or a number. Anything new or unexpected
therefore lands in the detail, where it can be erased.

THE CHAIN is made in the database under one lock, so any number of processes can write. Its first entry records the SHA-256 of
the log files that were used before, and where their own chain was already broken. Those files are read, never changed.

WHEN WRITING FAILS the app says so once in its own log and keeps working. What was lost is counted, and the next entry that can
be written is preceded by one that says how many are missing.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import threading
import time
import uuid
from collections import deque
from typing import Optional

from storage import database
from storage.space import only_person

MAX_QUEUED = 10_000
_IDS = ("actor", "dataset_id", "workspace_id", "token_id")
_BODY = frozenset("""event request_id method path status duration_ms source risk found flagged reason scope retry_after expected received bytes
    files rows provider outcome everywhere sessions kind version success elapsed_ms code_len counts matches disguised_marker error_type missing
    old_files role accepted kinds call_limit tool masked""".split())
_CODE = re.compile(r"[A-Za-z0-9_./{}-]{0,100}")


# ── one entry ────────────────────────────────────────────────────────────────

def _clean(value):
    """Text Postgres can store: no NUL and no half characters."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")[:2000]
    if isinstance(value, dict):
        return {_clean(str(k)): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value[:50]]
    return value if isinstance(value, (int, float, bool, type(None))) else _clean(str(value))


def _is_plain(value) -> bool:
    if isinstance(value, str):
        return _CODE.fullmatch(value) is not None
    if isinstance(value, dict):
        return all(_CODE.fullmatch(str(k)) and isinstance(v, int) for k, v in value.items())
    if isinstance(value, list):
        return all(isinstance(v, str) and _CODE.fullmatch(v) for v in value)
    return isinstance(value, (int, float, type(None)))


def _uuid(value) -> Optional[str]:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def split(record: dict) -> tuple[str, Optional[str]]:
    """(body, detail) as JSON text; the detail is None when there is nothing for it."""
    body, detail = {"ts": record["ts"]}, {}
    for key, value in record.items():
        if key == "ts" or value is None:
            continue
        if key in _IDS:
            if _uuid(value):
                body[key] = _uuid(value)
        elif key in _BODY and _is_plain(value):
            body[key] = value
        else:
            detail[key] = _clean(value)
    text = json.dumps(detail, ensure_ascii=False, sort_keys=True, default=str)
    if len(text) > 20_000:
        text = json.dumps({k: str(v)[:500] for k, v in list(detail.items())[:20]}, ensure_ascii=False, sort_keys=True)
    return json.dumps(body, sort_keys=True, separators=(",", ":")), text if detail else None


# ── the first entry ──────────────────────────────────────────────────────────

def old_files() -> list[dict]:
    """What the log files of the time before are: name, size, SHA-256, and the line where their own chain breaks first."""
    from audit import audit_log
    first, out = audit_log.log_path(), []
    for path in [first] + [f"{first}.{n}" for n in range(1, 6)]:
        if not os.path.isfile(path):
            continue
        with open(path, "rb") as f:
            data = f.read()
        chain = audit_log.verify_chain(path)
        out.append({"name": os.path.basename(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                    "chain_intact": chain["ok"], "chain_broken_at_line": chain["first_bad_line"]})
    return out


def _first_body() -> str:
    try:
        files = old_files()
    except OSError as e:                # said in the entry itself: it cannot be added later
        files = [{"unreadable": type(e).__name__}]
    return json.dumps({"ts": round(time.time(), 3), "event": "chain_started", "old_files": files}, sort_keys=True, separators=(",", ":"))


# ── writing ──────────────────────────────────────────────────────────────────

_queue: deque = deque()
_changed = threading.Condition()
_thread: Optional[threading.Thread] = None
_lost = 0
_said = False


def put(record: dict) -> None:
    global _thread, _lost
    entry = split(record)
    with _changed:
        if len(_queue) >= MAX_QUEUED:
            _lost += 1
            return
        _queue.append(entry)
        if _thread is None:
            _thread = threading.Thread(target=_run, name="audit-writer", daemon=True)
            _thread.start()
            atexit.register(flush, 3)
        _changed.notify_all()


def write_now(record: dict) -> None:
    """Writes one entry before it returns, or raises. For what must not happen without its entry."""
    body, detail = split(record)
    with database.transaction() as conn:
        _append(conn, body, detail)


def flush(seconds: float = 5) -> bool:
    """True when nothing is waiting any more."""
    with _changed:
        return _changed.wait_for(lambda: not _queue, seconds)


def _run() -> None:
    global _lost
    while True:
        with _changed:
            _changed.wait_for(lambda: _queue)
            entry = _queue[0]
        try:
            _write(*entry)
            problem = None
        except Exception as e:
            problem = e
        with _changed:
            if _queue:
                _queue.popleft()
            if problem is not None:
                _lost += 1
                if isinstance(problem, database.DatabaseUnavailable):       # each further try would wait for its time limit
                    _lost += len(_queue)
                    _queue.clear()
            _changed.notify_all()
        if problem is not None:
            _say(type(problem).__name__)


def _write(body: str, detail: Optional[str]) -> None:
    global _lost
    with database.transaction() as conn:
        missing = _lost
        if missing:
            _append(conn, json.dumps({"ts": round(time.time(), 3), "event": "entries_lost", "missing": missing}), None)
        _append(conn, body, detail)
    if missing:
        with _changed:
            _lost -= missing


def _append(conn, body: str, detail: Optional[str]) -> None:
    if conn.execute("SELECT ast_audit_write(%s, %s)", (body, detail)).fetchone()[0] is None:
        conn.execute("SELECT ast_audit_start(%s)", (_first_body(),))
        conn.execute("SELECT ast_audit_write(%s, %s)", (body, detail))


def _say(why: str) -> None:
    global _said
    if not _said:
        _said = True
        print(f"[audit_log] WARNING: audit entries could not be written ({why}). The app keeps working; the entries that are missing "
              "are counted. If this is the first start after an update, run: python -m storage.migrate", flush=True)


def reset_for_tests() -> None:
    global _lost, _said
    flush()
    with _changed:
        _lost, _said = 0, False


# ── reading ──────────────────────────────────────────────────────────────────

def verify(conn=None) -> dict:
    sql = "SELECT ok, entries, erased, first_bad, reason, last_hash FROM ast_audit_verify()"
    if conn is not None:
        row = conn.execute(sql).fetchone()
    else:
        with database.transaction() as own:
            row = own.execute(sql).fetchone()
    return dict(zip(("ok", "entries", "erased", "first_bad", "reason", "last_hash"), row))


def counts() -> dict:
    with database.transaction() as conn:
        return dict(conn.execute("SELECT event, entries FROM ast_audit_counts() ORDER BY event").fetchall())


def mine(person, kinds: list[str], limit: int, offset: int = 0) -> tuple[list[tuple], int]:
    """([(time, body, detail or None, whether the detail was erased)], how many there are), the newest first."""
    with database.transaction(only_person(person)) as conn:
        rows = conn.execute("SELECT created_at, body, detail, erased, total FROM ast_my_activity(%s, %s, %s)", (kinds, limit, offset)).fetchall()
    return [(at, json.loads(body), json.loads(detail) if detail else None, erased) for at, body, detail, erased, _ in rows], rows[0][4] if rows else 0
