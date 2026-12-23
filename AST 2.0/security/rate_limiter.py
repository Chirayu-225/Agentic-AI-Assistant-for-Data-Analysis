"""
rate_limiter.py — sliding-window rate limiting for the API.

WHY THIS EXISTS
    Every LLM-backed endpoint costs real money and real seconds, and the
    sandboxed-exec endpoints cost CPU and memory. The shared-secret header
    stops strangers, but nothing stopped a single session (a script, a
    stuck retry loop, a curious user mashing "Run") from firing hundreds
    of expensive calls — the Groq quota or the server's RAM would be the
    thing that finally said no. This puts a ceiling in front of that.

HOW IT KEYS REQUESTS
    Behind the Next.js server, every request reaches this API from the
    SAME network address, so per-IP limiting would throttle all users
    together. Limits are therefore keyed on the signed-in user, with a
    generous backstop per user on top. Only requests that turn out to have
    no user are counted per address (see api.py).

POLICY (requests per window; env var RATE_LIMIT_MULTIPLIER scales all)
    heavy  — auto-analyze, clean/agent: several LLM calls each
               4 / minute and 30 / hour
    medium — analyze, follow-up, multi-table, rag/query, rag/insights
               20 / minute and 200 / hour
    light  — profile, clean, rag/index: file parsing only
               30 / minute (for the reports shown for one file: per user and file)
    poll   — rag/index/status: asked about once a second while a document is indexed, no work done
               120 / minute
    outside — AI programs outside of the app: for each access token
               20 / minute, 200 / hour and 500 / day
    user   — backstop over everything one user asks:  300 / minute
    ip     — refused requests and sign-ins, per source address:  300 / minute

DESIGN NOTES
    - The app counts in the database (set_store, storage/request_counts.py),
      once for all its processes. That keeps the count of this window and
      of the one before, and estimates between them.
    - When the database cannot be asked, and in tools without one, the
      class below counts in this process only: a sliding-window LOG (a
      deque of timestamps per key), exact, its memory bounded by the
      largest limit in force.
    - Idle keys are pruned and the table is capped at MAX_KEYS so a flood
      of unique session ids can't grow memory without bound.
    - Rejections are returned with a Retry-After header (seconds).
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from typing import Callable, Optional

MAX_KEYS = 50_000

# group -> list of (max_requests, window_seconds)
POLICIES: dict[str, list[tuple[int, int]]] = {
    "heavy":  [(4, 60), (30, 3600)],
    "medium": [(20, 60), (200, 3600)],
    "light":  [(30, 60)],
    "poll":   [(120, 60)],
    "outside": [(20, 60), (200, 3600), (500, 86400)],
    "user":   [(300, 60)],
    "ip":     [(300, 60)],
}


def enabled() -> bool:
    return os.environ.get("RATE_LIMIT_ENABLED", "1") != "0"


def _multiplier() -> float:
    try:
        return max(float(os.environ.get("RATE_LIMIT_MULTIPLIER", "1")), 0.01)
    except ValueError:
        return 1.0


class SlidingWindowLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque] = {}
        self._max_window: dict[str, float] = {}
        self.allowed_total = 0
        self.rejected_total = 0

    def check(self, key: str, rules: list[tuple[int, float]]) -> tuple[bool, float]:
        """Records a hit for `key` if EVERY rule allows it.
        Returns (allowed, retry_after_seconds). A rejected request is not
        recorded, so hammering a limited endpoint doesn't extend the ban."""
        now = self._clock()
        longest = max(w for _, w in rules)
        with self._lock:
            dq = self._hits.get(key)
            if dq is None:
                if len(self._hits) >= MAX_KEYS:
                    self._prune(now, force=True)
                dq = self._hits[key] = deque()
            self._max_window[key] = max(self._max_window.get(key, 0), longest)

            while dq and now - dq[0] > longest:
                dq.popleft()

            retry_after = 0.0
            for limit, window in rules:
                in_window = [t for t in dq if now - t <= window]
                if len(in_window) >= limit:
                    # the oldest hit in this window must expire before one more fits
                    retry_after = max(retry_after, window - (now - in_window[0]))
            if retry_after > 0:
                self.rejected_total += 1
                return False, max(retry_after, 0.001)

            dq.append(now)
            self.allowed_total += 1
            if len(self._hits) > MAX_KEYS // 2 and self.allowed_total % 1000 == 0:
                self._prune(now)
            return True, 0.0

    def _prune(self, now: float, force: bool = False) -> None:
        dead = [k for k, dq in self._hits.items()
                if not dq or now - dq[-1] > self._max_window.get(k, 0)]
        for k in dead:
            self._hits.pop(k, None)
            self._max_window.pop(k, None)
        if force and len(self._hits) >= MAX_KEYS:
            # still full of live keys: drop the least recently active quarter
            by_age = sorted(self._hits, key=lambda k: self._hits[k][-1] if self._hits[k] else 0)
            for k in by_age[: MAX_KEYS // 4]:
                self._hits.pop(k, None)
                self._max_window.pop(k, None)

    def note(self, allowed: bool) -> None:
        """A request that was counted elsewhere, for stats()."""
        with self._lock:
            if allowed:
                self.allowed_total += 1
            else:
                self.rejected_total += 1

    def stats(self) -> dict:
        """Of this process since it started."""
        with self._lock:
            return {
                "trackedKeys": len(self._hits),
                "allowed": self.allowed_total,
                "rejected": self.rejected_total,
            }

    def forget(self, user: str) -> None:
        """Drops what was counted for this user, whose id is in the key."""
        with self._lock:
            for key in [k for k in self._hits if user in k]:
                self._hits.pop(key, None)
                self._max_window.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._max_window.clear()
            self.allowed_total = self.rejected_total = 0


limiter = SlidingWindowLimiter()
_store = None


def set_store(count) -> None:
    """count(group, key, rules) counts one request where every process sees it: 0 when it is allowed, else the seconds to wait.
    None from it means that it cannot count right now."""
    global _store
    _store = count


def rules_for(group: str) -> list[tuple[int, float]]:
    base = POLICIES[group]
    m = _multiplier()
    return [(max(int(round(n * m)), 1), w) for n, w in base]


def check(group: str, key: str) -> tuple[bool, float]:
    """Convenience wrapper: applies the named policy to `key`.
    Always allows when RATE_LIMIT_ENABLED=0."""
    if not enabled():
        return True, 0.0
    rules = rules_for(group)
    wait = _store(group, key, rules) if _store else None
    if wait is None:
        return limiter.check(f"{group}:{key}", rules)
    limiter.note(wait <= 0)
    return wait <= 0, wait
