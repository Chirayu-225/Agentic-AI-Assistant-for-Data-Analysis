"""
work_locks.py - locks and signals between the processes of the app, over one extra database connection for each process.

    with exclusive("turn", user_id, 20) as lock:     one process at a time. `lock` is None when it was not free in time
    lock.held()                                      asks the database: is it still ours?
    send(do="forget", owner=...)                     tells every other process; on_signal("forget", fn) hears it

The locks are PostgreSQL advisory locks. They belong to the connection, so those of a process that was killed are free at once.
When the connection is lost, its locks are gone and signals may have been missed. It is made again as soon as possible, and
then, in this order: running work takes its locks again or is told to stop (in_use.py), and every cache is emptied
(erasure/erase.py). Until then nothing that needs a lock begins: ready() raises DatabaseUnavailable.

A lock does not hold back the process that has it. That is why exclusive() also takes a lock between threads, and why
in_use.py counts the work inside this process.

Without a database (tools run by hand) there is one process, and only the locks between threads are used.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import queue
import select
import threading
import time
from typing import Callable, Iterator, Optional

import psycopg

from storage import database

CHANNEL = "ast_work"
STEP_S = 0.02                       # how often a lock that is not free is tried again
guard = threading.RLock()           # held for each use of the connection, never while waiting. in_use.py shares it

_conn = None
_url = ""
_number = 0                         # of the connection: a lock taken on an earlier one is gone
_connecting = threading.Lock()
_changed = threading.Event()        # there is a connection, or it was lost
_again = False                      # it was lost: make it again without being asked
_unsent: list[str] = []
_heard: "queue.SimpleQueue[Optional[dict]]" = queue.SimpleQueue()
_threads_started = False
_handlers: dict[str, Callable[[dict], None]] = {}
_on_new_connection: list[Callable[[], None]] = []
_on_missed: list[Callable[[], None]] = []


# ── the connection ───────────────────────────────────────────────────────────

def ready() -> bool:
    """True with a connection, made now if there is none. False when no database is configured. Call it without `guard`."""
    if not database.configured():
        return False
    if _conn is None or _url != database.url():
        _connect()
    return True


def _connect() -> None:
    global _conn, _url, _number, _again
    with _connecting:
        if _conn is not None and _url == database.url():
            return
        close()
        url = database.url()
        try:
            conn = psycopg.connect(url, connect_timeout=database.TIMEOUT_S, autocommit=True, application_name="ast locks")
            database.check_role(conn)
            conn.add_notify_handler(_receive)
            conn.execute(f"LISTEN {CHANNEL}")
        except psycopg.Error as e:
            raise database.DatabaseUnavailable(f"no connection for locks: {type(e).__name__}") from None
        with guard:
            _conn, _url, _again = conn, url, False
            _number += 1
            first = _number == 1
            try:
                for take_again in _on_new_connection:
                    take_again()
                for text in _unsent[:]:
                    ask("SELECT pg_notify(%s, %s)", (CHANNEL, text))
                    _unsent.remove(text)
            except BaseException:
                _lost()                 # not half of the locks: all of them or no connection
                raise
    _start_threads()
    _changed.set()
    if not first:
        _missed()


def close() -> None:
    """Gives every lock back. The next use makes a new connection."""
    global _conn, _again
    with guard:
        conn, _conn, _again = _conn, None, False
    if conn is not None:
        with contextlib.suppress(Exception):
            conn.close()


database.before_close(close)


def _lost() -> None:
    global _again
    close()
    with guard:
        _again = True
    _changed.set()
    _heard.put(None)


def ask(sql: str, values: tuple = (), user=None):
    """The first column of the one row. `user`: the person or workspace whose rows it may see."""
    with guard:
        conn = _conn
        if conn is None:
            raise database.DatabaseUnavailable("the connection for locks was lost")
        try:
            if user is None:
                return conn.execute(sql, values).fetchone()[0]
            with conn.transaction():
                for name, value in database.settings(user):
                    conn.execute("SELECT set_config(%s, %s, true)", (name, value))
                return conn.execute(sql, values).fetchone()[0]
        except (psycopg.OperationalError, psycopg.InterfaceError) as e:
            _lost()
            raise database.DatabaseUnavailable(f"the connection for locks was lost: {type(e).__name__}") from None


def confirm() -> None:
    """Makes sure that the connection, and with it every lock, is still there; after a loss it is made again first."""
    if not ready():
        return
    try:
        ask("SELECT 1")
    except database.DatabaseUnavailable:
        ready()


def on_new_connection(fn: Callable[[], None]) -> None:
    """fn() runs with `guard` held, before anybody else can use the connection."""
    _on_new_connection.append(fn)


# ── signals ──────────────────────────────────────────────────────────────────

def send(**signal) -> None:
    """To every other process of the app. Holds ids only, never a name or a value. Sent later when the connection is gone."""
    if not database.configured():
        return
    text = json.dumps(signal)
    try:
        ready()
        ask("SELECT pg_notify(%s, %s)", (CHANNEL, text))
    except database.DatabaseUnavailable:
        with guard:
            _unsent.append(text)


def on_signal(name: str, fn: Callable[[dict], None]) -> None:
    _handlers[name] = fn


def on_missed(fn: Callable[[], None]) -> None:
    """fn() runs when signals may have been missed."""
    _on_missed.append(fn)


def _missed() -> None:
    for fn in _on_missed:
        try:
            fn()
        except Exception as e:
            print(f"[locks] after a lost connection: {type(e).__name__}", flush=True)


def _receive(note) -> None:
    """Called while some thread uses the connection, so it only passes the signal on."""
    if _conn is None or note.pid != _conn.info.backend_pid:
        with contextlib.suppress(ValueError):
            _heard.put(json.loads(note.payload))


def _start_threads() -> None:
    global _threads_started
    with guard:
        if _threads_started:
            return
        _threads_started = True
    for work in (_listen, _handle):
        threading.Thread(target=work, name="locks" + work.__name__, daemon=True).start()


def _listen() -> None:
    while True:
        conn = _conn
        if conn is None:
            if not _again:
                _changed.clear()
                if _conn is None and not _again:
                    _changed.wait()
                continue
            with contextlib.suppress(Exception):
                if ready():
                    continue
            time.sleep(1)
            continue
        try:
            there = select.select([conn.fileno()], [], [], 1.0)[0]
        except (OSError, ValueError, psycopg.Error):
            there = True
        if there:
            with guard:
                if _conn is conn:
                    with contextlib.suppress(database.DatabaseUnavailable):
                        ask("SELECT 1")             # reading the answer also reads the signals


def _handle() -> None:
    while True:
        signal = _heard.get()
        if signal is None:
            _missed()
            continue
        try:
            _handlers.get(signal.get("do"), lambda s: None)(signal)
        except Exception as e:
            print(f"[locks] a signal could not be followed: {type(e).__name__}", flush=True)


# ── locks ────────────────────────────────────────────────────────────────────

def number(kind: str, key) -> int:
    return int.from_bytes(hashlib.sha256(f"ast {kind} {key}".encode()).digest()[:8], "big", signed=True)


class Lock:
    """One advisory lock. shared: any number of processes may have it, but not together with an exclusive one."""

    def __init__(self, kind: str, key, shared: bool = False):
        self.id, self._ending, self._on = number(kind, key), "_shared" if shared else "", None

    def take(self, seconds: float = 0) -> bool:
        if not ready():
            self._on = 0
            return True
        end = time.monotonic() + seconds
        while True:
            if self.take_now():
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(STEP_S)

    def take_now(self) -> bool:
        """One try on the connection there is. Allowed while `guard` is held: it never makes a new one."""
        with guard:
            if ask(f"SELECT pg_try_advisory_lock{self._ending}(%s)", (self.id,)):
                self._on = _number
        return self._on is not None

    def held(self) -> bool:
        if self._on == 0:
            return True
        try:
            with guard:
                return self._on == _number and ask("SELECT 1") == 1
        except database.DatabaseUnavailable:
            return False

    def release(self) -> None:
        with guard:
            on, self._on = self._on, None
            if on and on == _number and _conn is not None:
                with contextlib.suppress(database.DatabaseUnavailable):
                    ask(f"SELECT pg_advisory_unlock{self._ending}(%s)", (self.id,))


_between_threads: dict[tuple[str, str], threading.RLock] = {}


@contextlib.contextmanager
def exclusive(kind: str, key, seconds: float) -> Iterator[Optional[Lock]]:
    """For one thread of one process at a time; the thread that has it may take it again."""
    end = time.monotonic() + seconds
    thread = _between_threads.setdefault((kind, str(key)), threading.RLock())
    if not (thread.acquire(timeout=seconds) if seconds > 0 else thread.acquire(blocking=False)):
        yield None
        return
    try:
        lock = Lock(kind, key)
        if not lock.take(end - time.monotonic()):
            yield None
            return
        try:
            yield lock
        finally:
            lock.release()
    finally:
        thread.release()
