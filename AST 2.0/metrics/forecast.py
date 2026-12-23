"""
forecast.py - the next few periods of a figure, with a range, from five simple methods that are compared honestly.

    ahead(values, period, floor=None)     a Forecast, or NoForecast with the reason

HOW A METHOD IS CHOSEN. The past is replayed: standing at an earlier period, each method says the next ones from what was known then, and is
compared with what came. On the earlier half of these tests the methods compete. "Last value" is used unless another one is at least 5%
better. The range comes from the later half, so it is not judged by the tests that chose the method. It holds about 80 of 100 values.

    last value      as it was in the last period
    season          as it was a year ago, or a week ago for days
    mean            the mean of the last four
    drift           the average step from the first to the last value goes on
    smoothing       a mean in which newer values count more; how much more is chosen from the past alone

A distance is given only when at least 6 later tests exist for it: 23 periods for one step, 26 for four. A yearly pattern needs 3 years.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

import numpy as np

from metrics.periods import DAY, MONTH, WEEK

MOST_STEPS = 4
FIRST_TEST = 11                 # how many periods are known at the earliest test
LATER_TESTS = 6
SHARE = 0.8
BETTER_BY = 0.05
FEWEST = FIRST_TEST + 2 * LATER_TESTS
SEASON = {DAY: 7, WEEK: 52, MONTH: 12}
ALPHAS = (0.1, 0.2, 0.3, 0.5, 0.7, 0.9)

LAST, SEASONAL, MEAN, DRIFT, SMOOTH = "last", "season", "mean", "drift", "smoothing"
WORDS = {LAST: "the same as in the last period", SEASONAL: "the same as a year before", MEAN: "the mean of the last four periods", DRIFT: "the average step goes on",
         SMOOTH: "a mean in which newer periods count more"}
ASSUMES = "This assumes that the future behaves like the past. After a sudden change it is wrong."


class NoForecast(RuntimeError):
    """str(e) is written for the user."""


@dataclass(frozen=True)
class Step:
    value: float
    low: float
    high: float
    tests: int


@dataclass(frozen=True)
class Forecast:
    method: str
    steps: list[Step]
    typical_error: float            # the mean distance of the later tests, one period ahead
    words: str = ""


# ── the methods: what is known so far -> the next `steps` values ─────────────

def _last(y: np.ndarray, steps: int) -> np.ndarray:
    return np.full(steps, y[-1])


def _seasonal(season: int) -> Callable:
    return lambda y, steps: np.array([y[len(y) - season + i % season] for i in range(steps)])


def _mean(y: np.ndarray, steps: int) -> np.ndarray:
    return np.full(steps, y[-4:].mean())


def _drift(y: np.ndarray, steps: int) -> np.ndarray:
    return y[-1] + (y[-1] - y[0]) / (len(y) - 1) * np.arange(1, steps + 1)


def _smoothing(y: np.ndarray, steps: int) -> np.ndarray:
    best, level_of_best = math.inf, y[-1]
    for alpha in ALPHAS:
        level, missed = y[0], 0.0
        for v in y[1:]:
            missed += (v - level) ** 2
            level += alpha * (v - level)
        if missed < best:
            best, level_of_best = missed, level
    return np.full(steps, level_of_best)


def _methods(count: int, period: str) -> dict[str, Callable]:
    season = SEASON[period]
    return {LAST: _last, MEAN: _mean, DRIFT: _drift, SMOOTH: _smoothing, **({SEASONAL: _seasonal(season)} if count >= 3 * season else {})}


# ── the replay ───────────────────────────────────────────────────────────────

def replay(y: np.ndarray, methods: dict[str, Callable], first: int, steps: int) -> dict[str, list[list[float]]]:
    """{method: for each distance the misses, the earliest test first}. Each method is given a copy that ends at the test's own period."""
    out = {name: [[] for _ in range(steps)] for name in methods}
    for known in range(first, len(y)):
        for name, method in methods.items():
            said = method(y[:known].copy(), steps)
            for h in range(min(steps, len(y) - known)):
                out[name][h].append(abs(float(y[known + h] - said[h])))
    return out


def ahead(values: Sequence[Optional[float]], period: str, floor: Optional[float] = None) -> Forecast:
    """`values`: every finished period, the oldest first. `floor`: 0 for a figure that cannot be below it."""
    if any(v is None or not math.isfinite(v) for v in values):
        raise NoForecast("Some periods have no value, so there is no forecast.")
    if len(values) < FEWEST:
        raise NoForecast(f"A forecast needs at least {FEWEST} finished periods. There are {len(values)}.")
    y = np.array(values, dtype=float)
    methods = _methods(len(y), period)
    first = max(FIRST_TEST, SEASON[period]) if SEASONAL in methods else FIRST_TEST       # every method has the same tests
    steps = min(MOST_STEPS, len(y) - first - 2 * LATER_TESTS + 1)
    missed = replay(y, methods, first, steps)
    early = {name: float(np.mean([np.mean(m[:len(m) // 2]) for m in of])) for name, of in missed.items()}
    best = min(early, key=lambda name: (early[name], name != LAST))
    if early[best] > (1 - BETTER_BY) * early[LAST]:
        best = LAST
    said, out, wide = methods[best](y.copy(), steps), [], 0.0
    for h in range(steps):
        later = sorted(missed[best][h][len(missed[best][h]) // 2:])
        wide = max(wide, later[min(math.ceil((len(later) + 1) * SHARE), len(later)) - 1])       # further away is never more certain
        cut = lambda v: float(v) if floor is None else max(float(v), floor)
        out.append(Step(cut(said[h]), cut(said[h] - wide), cut(said[h] + wide), len(later)))
    one = missed[best][0]
    words = "the same as a week before" if best == SEASONAL and period == DAY else WORDS[best]
    return Forecast(best, out, float(np.mean(one[len(one) // 2:])), words)
