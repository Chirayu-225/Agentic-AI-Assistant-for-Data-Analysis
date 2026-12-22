"""
result_store.py - the last join results, kept in memory so they can be exported or used as a new dataset.

The page receives at most the first 5,000 rows; the export and the new dataset must hold all of them, and running the query
again would cost another model call. Each result belongs to the user who made it (session_id is the user's id): asking as
another user gives the same None as an id that never existed. Results expire after 30 minutes, and the oldest go first when memory fills up.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from typing import Optional

import pandas as pd

from storage import in_use

TTL_SECONDS = 30 * 60
MAX_BYTES = 256 * 1024 * 1024

_lock = threading.Lock()
_items: "OrderedDict[tuple[str, str], tuple[pd.DataFrame, int, float]]" = OrderedDict()
_clock = time.monotonic


def _drop_old(now: float) -> None:
    for key in [k for k, (_, _, at) in _items.items() if now - at > TTL_SECONDS]:
        del _items[key]
    while sum(size for _, size, _ in _items.values()) > MAX_BYTES:
        _items.popitem(last=False)


def put(session_id: str, df: pd.DataFrame) -> Optional[str]:
    """Keeps the table and returns its id, or None when it is too large to keep."""
    size = int(df.memory_usage(index=True, deep=True).sum())
    if size > MAX_BYTES // 2 or in_use.is_stopped(session_id):
        return None
    result_id = uuid.uuid4().hex
    with _lock:
        _items[(session_id, result_id)] = (df, size, _clock())
        _drop_old(_clock())
    return result_id


def get(session_id: str, result_id: str) -> Optional[pd.DataFrame]:
    with _lock:
        _drop_old(_clock())
        hit = _items.get((session_id, result_id))
        return hit[0] if hit else None


def forget(session_id: str, result_id: Optional[str] = None) -> None:
    """Drops one table of this user, or all of them."""
    with _lock:
        for key in [k for k in _items if k[0] == session_id and result_id in (None, k[1])]:
            del _items[key]


def clear() -> None:
    with _lock:
        _items.clear()
