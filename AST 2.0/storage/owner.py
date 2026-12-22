"""
owner.py - whose data the current request may use, for the caches that are keyed by content.

Two users can upload the very same file. A cache keyed by content alone would then hand one user an entry made for the other,
and nothing could be removed when one of them deletes their data. So the user id is part of every such key.

api.py sets the owner once, when it has confirmed who is asking. The readers and cleaners far below it ask for it here.
With no owner set (offline tools, tests) nothing is cached at all: forgetting the owner costs time, never privacy.
"""
from __future__ import annotations

import contextlib
import contextvars

from storage import in_use

_owner: contextvars.ContextVar[str] = contextvars.ContextVar("ast_owner", default="")


def set_owner(owner) -> None:
    """For the rest of this request, and for the threads that copy its context."""
    _owner.set(str(owner))


def current() -> str:
    """The user id, or "" when nobody is set or the user is being deleted: then do not cache."""
    return "" if in_use.is_stopped(_owner.get()) else _owner.get()


@contextlib.contextmanager
def acting_for(owner):
    token = _owner.set(str(owner))
    try:
        yield
    finally:
        _owner.reset(token)
