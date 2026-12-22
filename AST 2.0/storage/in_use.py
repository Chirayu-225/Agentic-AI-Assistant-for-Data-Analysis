"""
in_use.py - which users and documents this process is working for, and which of them are being deleted.

A deletion says stop(key) first. From then on no new work for the key begins, what already runs ends at its next step, and
nothing is written for it any more. wait_until_idle() then waits for what was running. Keys are user ids and document ids: random and
never used twice, so a stopped key stays stopped.

It covers this process. What another process or a stop in between leaves behind is found through the database (erasure/erase.py).
"""
from __future__ import annotations

import contextlib
import threading
import uuid

_changed = threading.Condition()
_working: dict[str, int] = {}
_stopped: set[str] = set()


class BeingDeleted(RuntimeError):
    """str(e) is written for the user."""

    def __init__(self):
        super().__init__("This is being deleted, so nothing more was done with it.")


def _key(key) -> str:
    return str(uuid.UUID(str(key)))


def begin(key) -> bool:
    """False when the key is being deleted: then do not start. Otherwise end(key) must follow."""
    with _changed:
        if _key(key) in _stopped:
            return False
        _working[_key(key)] = _working.get(_key(key), 0) + 1
        return True


def end(key) -> None:
    with _changed:
        left = _working.get(_key(key), 0) - 1
        if left > 0:
            _working[_key(key)] = left
        else:
            _working.pop(_key(key), None)
        _changed.notify_all()


@contextlib.contextmanager
def working(*keys):
    """Raises BeingDeleted when one of the keys is being deleted."""
    begun = []
    try:
        for key in keys:
            if not begin(key):
                raise BeingDeleted()
            begun.append(key)
        yield
    finally:
        for key in begun:
            end(key)


def stop(key) -> None:
    with _changed:
        _stopped.add(_key(key))


def go_on(key) -> None:
    """The deletion did not take place."""
    with _changed:
        _stopped.discard(_key(key))


def is_stopped(key) -> bool:
    try:
        return _key(key) in _stopped
    except ValueError:              # not an id: a plain name in a test or an offline tool
        return False


def refuse_if_stopped(key) -> None:
    if is_stopped(key):
        raise BeingDeleted()


def wait_until_idle(key, seconds: float, allowed: int = 0) -> bool:
    """True when at most `allowed` pieces of work are left: a request that deletes its own user is one itself."""
    with _changed:
        return _changed.wait_for(lambda: _working.get(_key(key), 0) <= allowed, seconds)
