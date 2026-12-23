"""
rules.py - what an alert rule means. Pure: from the computed values of a metric only, no database and no AI.

    read(kind, raw)                                 the checked settings. Raises Refused
    judge(kind, settings, period, values, start)    Finding: whether the figure of this period is outside, the facts, or why it cannot be said
    continues(...)                                  whether it was outside already in the period before, so that it is not said again
    percent(before, after)                          None from 0 or from below 0: a percentage would say nothing there

    limit      {"above": number or None, "below": number or None}
    change     {"percent": number, "direction": "up" | "down" | "both", "against": "before" | "year"}
    unusual    {}      outside of the band of metrics/unusual.py. A day is compared with the same weekday
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from metrics import periods, unusual

LIMIT, CHANGE, UNUSUAL, LATE, BROKEN = "limit", "change", "unusual", "late", "broken"
KINDS = (LIMIT, CHANGE, UNUSUAL)                # those of a figure; the other two are about a regular table


class Refused(ValueError):
    """str(e) is written for the user."""


@dataclass(frozen=True)
class Finding:
    outside: bool = False
    facts: dict = field(default_factory=dict)
    why_not: str = ""                           # in words, when nothing can be said


def _number(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > 1e15:
        raise Refused(f"Type a number for {what}.")
    return float(value)


def number_or_none(value, what: str) -> Optional[float]:
    return None if value is None else _number(value, what)


def read(kind: str, raw) -> dict:
    raw = {} if raw is None else raw
    if kind not in KINDS or not isinstance(raw, dict):
        raise Refused("There is no such rule.")
    if set(raw) - {LIMIT: {"above", "below"}, CHANGE: {"percent", "direction", "against"}, UNUSUAL: set()}[kind]:
        raise Refused("This rule is not complete.")
    if kind == LIMIT:
        above, below = (number_or_none(raw.get(k), "the limit") for k in ("above", "below"))
        if above is None and below is None:
            raise Refused("Type an upper or a lower limit.")
        if above is not None and below is not None and below >= above:
            raise Refused("The lower limit must be below the upper one.")
        return {"above": above, "below": below}
    if kind == CHANGE:
        by = _number(raw.get("percent"), "the change in percent")
        if not 0 < by <= 10_000:
            raise Refused("The change must be above 0 and at most 10,000 percent.")
        if raw.get("direction", "both") not in ("up", "down", "both") or raw.get("against", "before") not in ("before", "year"):
            raise Refused("This rule is not complete.")
        return {"percent": by, "direction": raw.get("direction", "both"), "against": raw.get("against", "before")}
    return {}


def percent(before: Optional[float], after: Optional[float]) -> Optional[float]:
    return None if before is None or after is None or before <= 0 else (after - before) / before * 100


def compared_with(start: date, period: str, against: str) -> date:
    return periods.year_before(start, period) if against == "year" else periods.step(start, period, -1)


def judge(kind: str, settings: dict, period: str, values: dict, start: date) -> Finding:
    """`values`: {start of a period: its value or None}."""
    now = values.get(start)
    if now is None:
        return Finding(why_not="There is no value for this period.")
    facts = {"value": now}
    if kind == LIMIT:
        above, below = settings.get("above"), settings.get("below")
        side = "above" if above is not None and now > above else "below" if below is not None and now < below else ""
        return Finding(True, {**facts, "side": side, "limit": settings[side]}) if side else Finding()
    if kind == CHANGE:
        other = compared_with(start, period, settings["against"])
        before = values.get(other)
        if before is None:
            return Finding(why_not=f"There is no value for {periods.name(other, period)} to compare with.")
        by = percent(before, now)
        if by is None:
            return Finding(why_not=f"The value of {periods.name(other, period)} is not above 0, so a change in percent says nothing.")
        out = abs(by) > settings["percent"] * (1 + 1e-9) and settings["direction"] in ("both", "up" if by > 0 else "down")
        return Finding(True, {**facts, "before": before, "beforeStart": other.isoformat(), "percent": by, "limit": settings["percent"], "against": settings["against"]}) if out else Finding()
    if kind == UNUSUAL:
        every = 7 if period == periods.DAY else 1
        past = [values.get(periods.step(start, period, -n * every)) for n in range(unusual.PERIODS, 0, -1)]
        try:
            low, high = unusual.band(past)
        except unusual.TooLittle as e:
            return Finding(why_not=str(e))
        return Finding(True, {**facts, "low": low, "high": high}) if not low <= now <= high else Finding()
    raise ValueError("no such rule")


def continues(kind: str, settings: dict, period: str, values: dict, start: date) -> bool:
    """A change is new each time. A figure that stays outside a limit or a band is not."""
    return kind in (LIMIT, UNUSUAL) and judge(kind, settings, period, values, periods.step(start, period, -1)).outside
