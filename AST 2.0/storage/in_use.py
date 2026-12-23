"""
in_use.py - which users, workspaces and documents the app is working for, and which of them are being deleted.

A deletion says stop(key) first. From then on no new work for the key begins, in any process, what already runs ends at its
next step, and nothing is written for it any more. wait_until_idle() then waits for what was running. After it, release(key), or
go_on(key) when the deletion did not take place. Keys are the ids of users, workspaces and documents: random and never
used twice, so the key of something deleted stays stopped. Work in a team is work for the team and for the person who does it.

Inside this process the work is counted. Between processes there are two locks for each key (work_locks.py):
    work   shared while a process works for the key; a deletion takes it exclusively, which waits for all of them
    stop   exclusive during a deletion. Work asks for it in passing, so none begins, also when the signal is still on its way
A process that is killed loses both, so nobody waits for it, and what it had stopped can go on.

When the connection with the locks was lost, running work takes its lock again. If that fails, or the user or document is gone
by then, the work is stopped. refuse_if_stopped() makes sure of this before anything is written.
"""
from __future__ import annotations

import contextlib
import threading
import time
import uuid
from typing import Callable, Optional

from storage import work_locks
from storage.space import Space

_changed = threading.Condition(work_locks.guard)
_working: dict[str, int] = {}
_owners: dict[str, Optional[Space]] = {}            # of a document that is worked on: its workspace
_shared: dict[str, work_locks.Lock] = {}
_stopped: set[str] = set()
_elsewhere: set[str] = set()                        # those of them that another process stopped: it may change its mind, or die
_deleting: dict[str, list[work_locks.Lock]] = {}
_afterwards: dict[str, Callable[[], None]] = {}


class BeingDeleted(RuntimeError):
    """str(e) is written for the user."""

    def __init__(self, text: str = "This is being deleted, so nothing more was done with it."):
        super().__init__(text)


def _key(key) -> str:
    return str(uuid.UUID(str(key)))


def _keys(key) -> list[str]:
    """A workspace that is used by a person stands for both. The personal one has the person's id."""
    return list(dict.fromkeys([_key(key.person), _key(key)])) if isinstance(key, Space) else [_key(key)]


# ── work ─────────────────────────────────────────────────────────────────────

def begin(key, owner=None) -> bool:
    """False when the key is being deleted: then do not start. Otherwise end(key) must follow. `owner`: for a document, its workspace.
    DatabaseUnavailable when it is not possible to know."""
    key = _key(key)
    online = work_locks.ready()
    with _changed:
        if key in _stopped:
            if not (online and key in _elsewhere and _nobody_deletes(key) and _is_there(key, owner)):
                return False
            _stopped.discard(key), _elsewhere.discard(key)
        if key not in _working:
            if online and not _join(key):
                return False
            _owners[key] = owner
        _working[key] = _working.get(key, 0) + 1
        return True


def end(key) -> None:
    key = _key(key)
    with _changed:
        left = _working.get(key, 0) - 1
        afterwards = _afterwards.get(key)
        if left > 0:
            _working[key] = left
        else:
            for kept in (_working, _owners, _afterwards):
                kept.pop(key, None)
            lock = _shared.pop(key, None)
            if lock is not None:
                lock.release()
        _changed.notify_all()
    if afterwards is not None:
        afterwards()


def enter(space: Space) -> bool:
    """begin() for the person and the workspace. leave(space) must follow when it is True."""
    begun = []
    try:
        for key in _keys(space):
            if not begin(key):
                return False
            begun.append(key)
        begun.clear()
        return True
    finally:
        for key in begun:
            end(key)


def leave(space: Space) -> None:
    for key in _keys(space):
        end(key)


def after_work(key, fn: Callable[[], None]) -> None:
    """fn() runs each time a piece of the work that is running for the key now ends: it may have put something back in memory."""
    with _changed:
        if _key(key) in _working:
            _afterwards[_key(key)] = fn


def _join(key: str) -> bool:
    """Takes the shared lock, passing the one that a deletion holds."""
    passing, lock = work_locks.Lock("stop", key, shared=True), work_locks.Lock("work", key, shared=True)
    if not passing.take_now():
        return False
    try:
        if not lock.take_now():
            return False
    finally:
        passing.release()
    _shared[key] = lock
    return True


def _nobody_deletes(key: str) -> bool:
    passing = work_locks.Lock("stop", key, shared=True)
    if not passing.take_now():
        return False
    passing.release()
    return True


def _is_there(key: str, owner) -> bool:
    if owner is None:
        return _is_known(key)
    return work_locks.ask("SELECT EXISTS (SELECT 1 FROM documents WHERE id = %s)", (key,), user=owner)


_is_known: Callable[[str], bool] = lambda key: True


def ask_who_is_there(fn: Callable[[str], bool]) -> None:
    """auth/accounts.py says whether a user or a workspace is there and not being deleted: only it reads the account tables."""
    global _is_known
    _is_known = fn


def _take_again() -> None:
    """There is a new connection, so every lock is gone. Called with the guard held."""
    _shared.clear()
    for key in list(_working):
        if key not in _stopped and not (_join(key) and _is_there(key, _owners.get(key))):
            _stopped.add(key), _elsewhere.add(key)


work_locks.on_new_connection(_take_again)


@contextlib.contextmanager
def working(user, *documents):
    """Raises BeingDeleted when the user or one of the documents is being deleted."""
    begun = []
    try:
        for key, owner in [*((k, None) for k in _keys(user)), *((d, user) for d in documents)]:
            if not begin(key, owner):
                raise BeingDeleted()
            begun.append(key)
        yield
    finally:
        for key in begun:
            end(key)


def is_stopped(key) -> bool:
    try:
        return any(k in _stopped for k in _keys(key))
    except ValueError:              # not an id: a plain name in a test or an offline tool
        return False


def refuse_if_stopped(key) -> None:
    """To be asked before something is written."""
    with contextlib.suppress(ValueError):
        if any(k in _shared for k in _keys(key)):
            work_locks.confirm()
    if is_stopped(key):
        raise BeingDeleted()


# ── a deletion ───────────────────────────────────────────────────────────────

def stop(key, seconds: float = 0) -> bool:
    """False when another process is deleting it and was not done within `seconds`."""
    key = _key(key)
    with _changed:
        _stopped.add(key)
        _elsewhere.discard(key)
        if key in _deleting and _deleting[key][0].held():
            return True
    lock = work_locks.Lock("stop", key)
    if not lock.take(seconds):
        return False
    _deleting[key] = [lock]
    work_locks.send(do="stop", key=key)
    return True


def wait_until_idle(key, seconds: float, allowed: int = 0) -> bool:
    """True when at most `allowed` pieces of work are left here, and none in another process: a request that deletes its own user
    is one itself. After stop(key), which it keeps in force."""
    key, until = _key(key), time.monotonic() + seconds
    with _changed:
        if not _changed.wait_for(lambda: _working.get(key, 0) <= allowed, seconds):
            return False
    locks = _deleting.get(key, [])
    if len(locks) != 1:
        return all(lock.held() for lock in locks)
    lock = work_locks.Lock("work", key)
    if not lock.take(until - time.monotonic()):
        return False
    locks.append(lock)
    return True


def still_alone(*keys) -> bool:
    """Whether the locks of these deletions are still held. They are lost with the connection."""
    return all(lock.held() for key in keys for lock in _deleting.get(_key(key), []))


def release(key) -> None:
    """The deletion has ended. The key stays stopped."""
    for lock in _deleting.pop(_key(key), []):
        lock.release()


def go_on(key) -> None:
    """The deletion did not take place."""
    with _changed:
        _stopped.discard(_key(key))
    release(key)
    work_locks.send(do="go on", key=_key(key))


def gone(keys) -> None:
    """These were deleted: said once more, for a process that missed the first signal."""
    for key in keys:
        work_locks.send(do="stop", key=_key(key))


def _stop_signal(signal: dict) -> None:
    with _changed:
        if signal["key"] not in _stopped:
            _stopped.add(signal["key"]), _elsewhere.add(signal["key"])


def _go_on_signal(signal: dict) -> None:
    with _changed:
        if signal["key"] in _elsewhere:
            _stopped.discard(signal["key"]), _elsewhere.discard(signal["key"])


work_locks.on_signal("stop", _stop_signal)
work_locks.on_signal("go on", _go_on_signal)
