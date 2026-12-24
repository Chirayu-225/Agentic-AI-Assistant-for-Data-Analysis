"""
unusual.py - whether a figure is outside of what it usually is.

    band(past)      (low, high) around the median of the last 12 values before it, or TooLittle with the reason

The band is the median ± 4 x 1.4826 x MAD, where MAD is the median distance from the median. Both ignore a few odd values, so one bad week
does not widen it. Measured on random numbers without any change: a false alarm in about 1.5% of checks (docs/design/phase-2.md, section 4).
"""
from __future__ import annotations

import math
from statistics import median
from typing import Optional, Sequence

PERIODS = 12
FACTOR = 4 * 1.4826


class TooLittle(RuntimeError):
    """str(e) is written for the user."""


def band(past: Sequence[Optional[float]]) -> tuple[float, float]:
    """`past`: the values before the one that is looked at, the oldest first. A period without a value counts as missing."""
    last = [v for v in past[-PERIODS:] if v is not None and math.isfinite(v)]
    if len(last) < PERIODS:
        raise TooLittle(f"There are fewer than {PERIODS} earlier periods with a value, so it cannot be said what is usual.")
    middle = median(last)
    spread = median(abs(v - middle) for v in last)
    if spread <= 1e-12 * max(abs(middle), 1.0):
        raise TooLittle("The earlier values are almost all the same, so it cannot be said what is usual.")
    return middle - FACTOR * spread, middle + FACTOR * spread
