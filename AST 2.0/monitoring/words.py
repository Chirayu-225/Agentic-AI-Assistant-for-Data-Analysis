"""
words.py - the sentences about figures: of an alert, of a change and its parts, of a forecast. Made from facts, without AI. They say
where and how much, never why: no "because", no "caused by" (tests/monitoring/test_why.py reads every sentence). A figure is written here as on the page (AST NextJS/lib/figures.ts).
"""
from __future__ import annotations

from datetime import date

from metrics import periods
from monitoring import rules

_BEFORE = ("₹", "$", "€", "£", "¥")


def figure(value, unit: str = "") -> str:
    if value is None:
        return "not available"
    text = f"{abs(value):.3g}" if value and abs(value) < 0.1 else f"{abs(value):,.2f}"
    if "e" in text:
        text = f"{abs(value):.10f}"
    text = text.rstrip("0").rstrip(".") if "." in text else text
    if unit in _BEFORE and text[-2:-1] == ".":
        text += "0"                                     # money with decimals has two: ₹2,246.40
    text = f"{unit}{text}" if unit in _BEFORE else f"{text}%" if unit == "%" else f"{text} {unit}" if unit else text
    return ("−" if value < 0 and text.strip("0.") else "") + text


def when(start: date, period: str) -> str:
    return ("on " if period == periods.DAY else "in the " if period == periods.WEEK else "in ") + periods.name(start, period)


def _day(text) -> date:
    return date.fromisoformat(text)


def sentence(kind: str, start: date, facts: dict) -> str:
    unit, name, period = facts.get("unit", ""), facts.get("metric", ""), facts.get("period", periods.WEEK)
    value = figure(facts.get("value"), unit)
    if kind == rules.LIMIT:
        out = f"{name} was {value} {when(start, period)}. That is {facts['side']} the limit of {figure(facts['limit'], unit)}."
    elif kind == rules.CHANGE:
        moved = "rose" if facts["percent"] > 0 else "fell"
        out = f"{name} {moved} by {figure(abs(facts['percent']), '%')} {when(start, period)}: from {figure(facts['before'], unit)} in {the(facts['beforeStart'], period)} to {value}."
    elif kind == rules.UNUSUAL:
        out = f"{name} was {value} {when(start, period)}. Usually it is between {figure(facts['low'], unit)} and {figure(facts['high'], unit)}."
    elif kind == rules.LATE:
        out = f"Newer data for {facts.get('feed', 'this regular table')} was expected by {periods.words(start)}. The data now ends on {periods.words(_day(facts['completeTo']))}."
    else:
        out = " ".join(f"{p['metric']}: {p['text']}" if p.get("metric") else p["text"] for p in facts.get("problems", [])) or "Something could not be computed."
    now = facts.get("revised")
    return out + (f" This value was revised from {value} to {figure(now['to'], unit)}." if now else "")


def the(day, period: str) -> str:
    return ("the " if period == periods.WEEK else "") + periods.name(day if isinstance(day, date) else _day(day), period)


# ── a change ─────────────────────────────────────────────────────────────────

def by(before, after, unit: str = "") -> str:
    """"rose by 12.5%". From 0, or from below 0, a percentage says nothing: then the plain difference."""
    if before is None or after is None:
        return ""
    if after == before:
        return "did not change"
    much = figure(round(abs(after - before) / before * 100, 1) or abs(after - before) / before * 100, "%") if before > 0 else figure(abs(after - before), unit)
    return f"{'rose' if after > before else 'fell'} by {much}"


def changed(name: str, before, after, unit: str, before_start: date, after_start: date, period: str) -> str:
    moved = by(before, after, unit)
    if not moved:
        return f"{name} has no value {when(before_start if before is None else after_start, period)}, so there is no change to look at."
    if moved == "did not change":
        return f"{name} was {figure(after, unit)} {when(after_start, period)}, as {when(before_start, period)}."
    return f"{name} {moved} {when(after_start, period)}: from {figure(before, unit)} in {the(before_start, period)} to {figure(after, unit)}."


def split(column: str, found, unit: str) -> str:
    """One sentence about the largest part. `found` is a metrics.breakdown.Breakdown."""
    if not found.adds_up:
        return f"By {column}, side by side. These differences do not add up to the change."
    if not found.change or not found.pieces or not found.pieces[0].part:
        return f"By {column}, nothing moved."
    top = found.pieces[0]
    what = {"new": ", which is new", "ended": ", which is not there any more"}.get(top.state, "")
    signed = ("+" if top.part > 0 else "") + figure(top.part, unit)
    whole = ("+" if found.change > 0 else "") + figure(found.change, unit)
    return f"By {column}, the largest part is {top.group}{what}: {signed} of {whole}."


def expected(name: str, step: dict, said, unit: str, start: date, period: str) -> str:
    return (f"{name} may be about {figure(step['value'], unit)} {when(start, period)}, and probably between {figure(step['low'], unit)} and {figure(step['high'], unit)}. "
            f"Method: {said.words}. In earlier {period}s it was off by {figure(said.typical_error, unit)} on average.")


def against(value, target, unit: str) -> str:
    """The words of a value beside its target. Whether that is good is not said."""
    if value is None or target is None:
        return ""
    if value == target:
        return f"That is the target of {figure(target, unit)}."
    return f"That is {figure(abs(value - target), unit)} {'above' if value > target else 'below'} the target of {figure(target, unit)}."


def slots(name: str, unit: str, before, after, before_name: str, after_name: str) -> dict[str, str]:
    """A change as single phrases, each with its own context, for sentences that somebody else puts together (agents/writer.py)."""
    out = {"name": name, "now": f"{figure(after, unit)} in the {after_name}"} if after is not None else {}
    if out and before is not None:
        out |= {"before": f"{figure(before, unit)} in the {before_name}", "change": f"{by(before, after, unit)} against the {before_name}"}
    return out


def expected_slot(step: dict, unit: str, period: str) -> str:
    name = step["name"] if period == periods.WEEK else f"{period} {step['name']}"
    return f"expected to be about {figure(step['value'], unit)} in the {name}, and probably between {figure(step['low'], unit)} and {figure(step['high'], unit)}"


def inside(sentence: str) -> str:
    """A sentence of this module as a part of another one: without its full stop, and beginning small."""
    return sentence[:1].lower() + sentence[1:].rstrip(".")
