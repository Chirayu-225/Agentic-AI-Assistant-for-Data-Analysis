"""
words.py - the sentence of an alert, made from its facts. No AI. A figure is written here as on the page (AST NextJS/lib/figures.ts).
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
        out = f"{name} {moved} by {figure(abs(facts['percent']), '%')} {when(start, period)}: from {figure(facts['before'], unit)} in {_the(facts['beforeStart'], period)} to {value}."
    elif kind == rules.UNUSUAL:
        out = f"{name} was {value} {when(start, period)}. Usually it is between {figure(facts['low'], unit)} and {figure(facts['high'], unit)}."
    elif kind == rules.LATE:
        out = f"Newer data for {facts.get('feed', 'this regular table')} was expected by {periods.words(start)}. The data now ends on {periods.words(_day(facts['completeTo']))}."
    else:
        out = " ".join(f"{p['metric']}: {p['text']}" if p.get("metric") else p["text"] for p in facts.get("problems", [])) or "Something could not be computed."
    now = facts.get("revised")
    return out + (f" This value was revised from {value} to {figure(now['to'], unit)}." if now else "")


def _the(day: str, period: str) -> str:
    return ("the " if period == periods.WEEK else "") + periods.name(_day(day), period)
