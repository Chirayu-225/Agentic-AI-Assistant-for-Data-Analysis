"""
text.py - the text of a brief: written from its facts by templates, and what a person changed in it.

    written(facts)                       the lines, without AI. Always available
    slots(facts), with_summary(...)      the same facts for one AI call (agents/writer.py), and its sentences above the text
    changed(old, facts, new, writer)     the lines after a person wrote. A line that was not written by code is marked with that person,
                                         and as typed when it holds a figure
    has_figure(text)                     a digit of any script, or a number in words

A line is {"text"}, with "ai" when the AI put computed phrases together. One of a person is {"text", "by": number of the person, "typed": whether it holds a figure}.
"""
from __future__ import annotations

import re

from monitoring import words

MOST_LINES, MOST_LENGTH, SPOKEN_OF = 80, 1000, 10

_WORDS = set("""zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty
sixty seventy eighty ninety hundred hundreds thousand thousands lakh lakhs crore crores million millions billion billions dozen dozens half halves third thirds quarter quarters
double doubled doubles doubling twice triple tripled triples tripling thrice quadruple quadrupled halved halving twofold threefold tenfold percent percentage pct""".split())


class Refused(ValueError):
    """str(e) is written for the user."""


def has_figure(text: str) -> bool:
    return any(c.isnumeric() for c in text) or any(w in _WORDS for w in re.findall(r"[^\W\d_]+", text.casefold()))


def written(facts: dict) -> list[dict]:
    figures = facts["figures"]
    out = [" ".join(p for p in (f["sentence"], f["againstTarget"], f["where"]) if p) for f in figures[:SPOKEN_OF] if f["sentence"]]
    if any(f["where"] for f in figures[:SPOKEN_OF]):
        out.append(facts["note"])
    if len(figures) > SPOKEN_OF:
        out.append(f"{len(figures) - SPOKEN_OF} more figures are in the table.")
    out += [f["expected"]["sentence"] for f in figures[:SPOKEN_OF] if f["expected"]]
    return [{"text": t} for t in out]


def slots(facts: dict) -> dict[str, dict[str, str]]:
    """The facts for the writer, as phrases that code made (agents/writer.py). The largest changes first."""
    out: dict = {}
    for i, f in enumerate(facts["figures"][:SPOKEN_OF], 1):
        one = words.slots(f["name"], f["unit"], f["before"], f["value"], "week before", facts["name"])
        if not one:
            continue
        if f["againstTarget"]:
            one["target"] = words.inside(f["againstTarget"]).removeprefix("that ")
        if f["where"]:
            one["where"] = words.inside(f["where"])
        if f["expected"]:
            e = f["expected"]
            one["expected"] = f"expected to be about {words.figure(e['value'], f['unit'])} in the {e['name']}, and probably between {words.figure(e['low'], f['unit'])} and {words.figure(e['high'], f['unit'])}"
        out[f"f{i}"] = one
    count = len(facts["alerts"]) + facts["moreAlerts"]
    if count:
        out["a1"] = {"count": f"{count} open alert{'' if count == 1 else 's'}"}
    return out


def with_summary(lines: list[dict], said: list[str]) -> list[dict]:
    """The sentences of the AI come first, instead of earlier ones. The text of the templates and of people stays."""
    return [{"text": t, "ai": True} for t in said] + [x for x in lines if not x.get("ai")]


def changed(old: list[dict], facts: dict, new: list[str], writer: int) -> list[dict]:
    ours = {line["text"]: line for line in [*written(facts), *(x for x in old if "by" not in x)]}
    theirs = {line["text"]: line for line in old if "by" in line}
    out = []
    for text in new:
        text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
        if not text:
            continue
        if len(text) > MOST_LENGTH:
            raise Refused(f"A paragraph can have up to {MOST_LENGTH:,} characters.")
        out.append(ours.get(text) or theirs.get(text) or {"text": text, "by": writer, "typed": has_figure(text)})
    if not out:
        raise Refused("A brief cannot be empty.")
    if len(out) > MOST_LINES:
        raise Refused(f"A brief can have up to {MOST_LINES} paragraphs.")
    return out
