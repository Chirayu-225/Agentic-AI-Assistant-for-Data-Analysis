"""
breakdown.py - where a change is: the difference between two periods in parts that add up to it exactly.

    explain(definition, before, after, whole_before, whole_after)     a Breakdown, or Withheld with the reason

Sum and count     part = value now - value before
Average, ratio    w is a group's share of the lower number, r its rate, R the rate of the whole; 0 is before and 1 is now
                      the group itself changed          w1 (r1 - r0)
                      it became larger or smaller       (w1 - w0) (r0 - R0)
                      it is new                         w1 (r1 - R0)
                      it ended                          -w0 (r0 - R0)
Everything else   the groups side by side. Their differences do not add up, so none of them has "a part"

It says where a change is, never what caused it. The parts are added up again here; when that is not the change, nothing is returned.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from metrics.definition import AVG, Definition
from metrics.values import Groups

TOLERANCE = 1e-9


class Withheld(RuntimeError):
    """str(e) is written for the user."""


@dataclass(frozen=True)
class Piece:
    group: str
    before: Optional[float]
    after: Optional[float]
    part: Optional[float] = None            # of the change. None: such parts do not add up
    itself: Optional[float] = None          # of a rate: what the group changed itself ...
    size: Optional[float] = None            # ... and what comes from its becoming larger or smaller, new or gone
    state: str = "both"                     # both, new, ended


@dataclass(frozen=True)
class Breakdown:
    before: Optional[float]
    after: Optional[float]
    change: Optional[float]
    pieces: list[Piece] = field(default_factory=list)       # the largest part first
    adds_up: bool = True

    @property
    def held_by_three(self) -> float:
        """How much of the movement the three largest groups hold, 0 to 1. Splits are ranked by it."""
        moved = [abs(p.part) for p in self.pieces if p.part is not None]
        return sum(sorted(moved, reverse=True)[:3]) / sum(moved) if sum(moved) > 0 else 0.0


def _close(a: float, b: float, scale: float) -> bool:
    return math.isclose(a, b, rel_tol=TOLERANCE, abs_tol=TOLERANCE * max(scale, 1e-300))


def _state(name: str, before: Groups, after: Groups) -> str:
    return "both" if name in before and name in after else "new" if name in after else "ended"


def _checked(whole0, whole1, pieces: list[Piece], scale: float) -> Breakdown:
    change = whole1 - whole0
    if not all(math.isfinite(p.part) for p in pieces) or not _close(math.fsum(p.part for p in pieces), change, scale):
        raise Withheld("The parts do not add up to the change, so they are not shown.")
    return Breakdown(whole0, whole1, change, sorted(pieces, key=lambda p: (-abs(p.part), p.group)))


def _of_a_sum(before: Groups, after: Groups, whole0: float, whole1: float) -> Breakdown:
    names = [*before, *(g for g in after if g not in before)]
    at = lambda groups, g: groups.get(g, (0.0, None))[0] or 0.0
    for groups, whole in ((before, whole0), (after, whole1)):
        values = [at(groups, g) for g in groups]
        if not _close(math.fsum(values), whole, math.fsum(map(abs, values))):
            raise Withheld("The groups do not add up to the whole, so they are not shown.")
    pieces = [Piece(g, at(before, g), at(after, g), at(after, g) - at(before, g), state=_state(g, before, after)) for g in names]
    return _checked(whole0, whole1, pieces, math.fsum(abs(p.before) + abs(p.after) for p in pieces))


def _of_a_rate(before: Groups, after: Groups, whole0: tuple, whole1: tuple) -> Breakdown:
    for groups, (top, below) in ((before, whole0), (after, whole1)):
        if not below or below < 0:
            raise Withheld("In one of the two periods there is nothing to divide by, so the change has no parts.")
        for over, under in groups.values():
            if (under or 0) < 0:
                raise Withheld("A group is below zero in the lower number, so shares of it make no sense.")
            if not under and over:
                raise Withheld("A group has nothing to divide by, so the change has no parts.")
        for i, total in ((0, top), (1, below)):
            values = [g[i] or 0.0 for g in groups.values()]
            if not _close(math.fsum(values), total or 0.0, math.fsum(map(abs, values))):
                raise Withheld("The groups do not add up to the whole, so they are not shown.")
    has = lambda groups: {g: v for g, v in groups.items() if v[1]}          # a group without anything below the line is not there
    before, after = has(before), has(after)
    rate0, rate1 = (whole0[0] or 0.0) / whole0[1], (whole1[0] or 0.0) / whole1[1]
    pieces = []
    for g in [*before, *(g for g in after if g not in before)]:
        state = _state(g, before, after)
        w0, r0 = (before[g][1] / whole0[1], (before[g][0] or 0.0) / before[g][1]) if state != "new" else (0.0, None)
        w1, r1 = (after[g][1] / whole1[1], (after[g][0] or 0.0) / after[g][1]) if state != "ended" else (0.0, None)
        itself = w1 * (r1 - r0) if state == "both" else 0.0
        size = (w1 - w0) * (r0 - rate0) if state == "both" else w1 * (r1 - rate0) if state == "new" else -w0 * (r0 - rate0)
        pieces.append(Piece(g, r0, r1, itself + size, itself, size, state))
    return _checked(rate0, rate1, pieces, max((abs(r) for p in pieces for r in (p.before, p.after) if r is not None), default=0.0))


def explain(definition: Definition, before: Groups, after: Groups, whole_before: tuple, whole_after: tuple) -> Breakdown:
    if definition.adds_up:
        return _of_a_sum(before, after, whole_before[0] or 0.0, whole_after[0] or 0.0)
    if definition.is_rate:
        return _of_a_rate(before, after, whole_before, whole_after)
    if definition.below or definition.calculation.agg == AVG:
        value = lambda pair: pair[0] / pair[1] if pair and pair[0] is not None and pair[1] else None
    else:
        value = lambda pair: pair[0] if pair else None
    pieces = [Piece(g, value(before.get(g)), value(after.get(g)), state=_state(g, before, after)) for g in [*before, *(g for g in after if g not in before)]]
    difference = lambda p: abs((p.after or 0.0) - (p.before or 0.0))
    v0, v1 = value(whole_before), value(whole_after)
    return Breakdown(v0, v1, v1 - v0 if v0 is not None and v1 is not None else None, sorted(pieces, key=lambda p: (-difference(p), p.group)), adds_up=False)
