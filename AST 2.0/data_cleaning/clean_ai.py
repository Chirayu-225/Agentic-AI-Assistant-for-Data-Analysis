"""
clean_ai.py - one AI call may help with the open questions about a file whose layout is new (section 14 of docs/design/cleaning-engine.md).

    evidence(look)                              how each column looks: type, shares, shapes, counts, and the values of a column with few of them
    layout(columns)                             the signature of a layout: files with the same columns share one call
    packet(columns, cards, standard)            the text for the AI, and what its ids stand for. Says what it contains, for llm/gate.py
    understood(raw, ids)                        what can be used of the reply

The reply can only name ids that the packet gave out: a choice that a card offers anyway, a role from ROLES, two values of one column. Anything
else is thrown away, so nothing in a file or a reply can add an operation, write a sentence for a card, or decide something. A person sees the
choice marked as "suggested by AI, not checked", and nothing is ticked.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from typing import NamedTuple

from data_cleaning import clean_schema as schema
from llm import gate
from security import pii_redaction, sending
from security.prompt_injection_guard import wrap_untrusted

MOST_QUESTIONS, MOST_PAIRS, LONGEST_REPLY = 30, 10, 20_000
ROLES = {"identifier": "names one thing in each row", "amount": "an amount of money", "quantity": "a number of things", "price": "a price for one", "date": "a day or a time",
         "category": "one of a few groups", "person": "a person", "place": "a place", "text": "free text"}
# Every question that may be put to the AI, in the app's own words. The words of the card can hold a value or a count, so they are not sent.
ASKS = {
    "decimal_sign": ("Which sign separates the decimals in this column?", {"point": "the stop", "comma": "the comma"}),
    "date_order": ("In which order are the dates of this column written?", {"day": "day before month", "month": "month before day"}),
    "date_reading": ("Is a text such as May-25 a month and a year?", {"month": "yes, a month and a year", "keep": "no, or not clear"}),
    "century": ("Which century do years with two digits belong to?", {"1930": "1930 to 2029", "2000": "2000 to 2099", "1900": "1900 to 1999"}),
    "dash": ("What does a cell with only a dash mean?", {"zero": "0", "blank": "missing"}),
    "placeholder_text": ("What does a word such as N/A or unknown, or a day such as 1900-01-01, mean here?", {"blank": "missing", "keep": "a value of its own"}),
    "placeholder_number": ("Some cells hold a number such as 999999. Does it stand for missing?", {"blank": "yes, missing", "keep": "no, it is a real value"}),
    "unread_text": ("Most values are numbers or dates and some are not. Should the column be read as such?", {"read": "yes", "keep": "no, it is text"}),
    "yes_no": ("Do the values of this column mean yes and no?", {"read": "yes", "keep": "no"}),
    "spaces": ("All values have the same length with spaces around them. Do the spaces matter?", {"trim": "no, take them away", "keep": "yes, keep them"}),
}


class Asked(NamedTuple):
    questions: dict             # {"q1": (question id, {"a": key})}
    columns: dict               # {"c1": name}
    values: dict                # {"c1": {"v1": text}}: only what was sent


# ── how a file looks ─────────────────────────────────────────────────────────

def evidence(look) -> list:
    """One dict for each column. It holds values, so it stays with the examples of the cards; packet() decides what of it may be sent."""
    out, n = [], len(look.table)
    for name, counts, cells, native in zip(look.names, look.counts, look.cells, (look.table.native.get(j) for j in range(len(look.names)))):
        filled = sum(counts.values())
        numbers = sum(counts[t] for t in cells if t in counts)
        kind = {"number": "number", "date": "date", "yes_no": "boolean"}.get(native) or ("empty" if not filled else "number" if numbers > 0.9 * filled else "mixed" if numbers > 0.1 * filled else "string")
        shapes = Counter()
        for t, k in counts.most_common(500):
            shapes[schema.pattern_signature(t)] += k
        few = 0 < len(counts) <= schema.TOPK_MAX_CARDINALITY and kind == "string"
        out.append({"name": name, "type": kind, "blank": round(1 - filled / n, 4) if n else 0.0, "distinct": len(counts), "shapes": [[s, round(k / filled, 4)] for s, k in shapes.most_common(5)] if filled else [],
                    "values": [[t, k] for t, k in counts.most_common()] if few else []})
    return out


def layout(columns: list) -> str:
    """The names in their order. Where a file has none, what the columns hold too: many files have a “Column 1”."""
    named = [re.fullmatch(r"(column|c)[ _]?\d+", c["name"].casefold()) is None for c in columns]
    said = [[c["name"].casefold(), "" if any(named) else c["type"]] for c in columns]
    return hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest()


# ── what is sent ─────────────────────────────────────────────────────────────

def _cleared(column: dict, held: set) -> bool:
    """Whether the values of this column may be listed: few, and nothing about its name or a value of it says that it is about a person."""
    return bool(column["values"]) and column["name"] not in held and all(pii_redaction.redact_pii(t)[0] == t for t, _ in column["values"])


def packet(columns: list, cards: list, standard: bool) -> tuple:
    """-> (the text, what its ids stand for). (None, None) when no open question is one for the AI."""
    if any(c["key"].startswith("header:") for card in cards for c in card["choices"]):
        return None, None                               # nobody knows yet whether the names are names, or the first row of the data
    ids = {f"c{i}": c for i, c in enumerate(columns, 1)}
    by_name = {c["name"]: i for i, c in ids.items()}
    questions, lines = {}, []
    for card in cards:
        offered = {c["key"] for c in card["choices"]}
        words, choices = ASKS.get("century" if card["rule"] == "date_reading" and "1930" in offered else card["rule"], ("", {}))
        may = [k for k in choices if k in offered]
        if card["column"] not in by_name or len(may) < 2 or len(questions) == MOST_QUESTIONS:
            continue
        letters = dict(zip("abc", may))
        questions[f"q{len(questions) + 1}"] = (card["question"], letters)
        lines.append(f"q{len(questions)}: column {by_name[card['column']]}. {words} " + ", ".join(f"{a} = {choices[k]}" for a, k in letters.items()))
    held = set(pii_redaction.withheld_columns([c["name"] for c in columns]))
    values = {i: {f"v{k}": t for k, (t, _) in enumerate(c["values"][:schema.TOPK_MAX_VALUES], 1)} for i, c in ids.items() if standard and _cleared(c, held)}
    if not questions and not any(len(v) > 1 for v in values.values()):
        return None, None
    kinds = {}
    wanted = {i for i, c in ids.items() if any(card["column"] == c["name"] for card in cards)}
    said = []
    for i in sorted(ids, key=lambda i: (i not in wanted, int(i[1:])))[:schema.MAX_PACKET_COLUMNS]:
        c = ids[i]
        kinds[i] = c["name"]
        row = {"id": i, "name": schema.sanitize_text(c["name"], schema.MAX_NAME_LEN), "type": c["type"]}
        if standard:
            row.update(blank=c["blank"], distinct=c["distinct"])
            row["shapes" if c["name"] not in held else "values"] = c["shapes"] if c["name"] not in held else pii_redaction.WITHHELD
            if i in values:
                row["values"] = {v: schema.sanitize_text(t, schema.MAX_VALUE_LEN) for v, t in values[i].items()}
        said.append(row)
    while schema.estimate_tokens(said) > schema.PACKET_TOKEN_BUDGET and len(said) > 1:
        kinds.pop(said.pop()["id"])
    values = {i: v for i, v in values.items() if i in kinds}
    text = f"""You help a person to clean a table. You see how its columns look, never its rows. The person decides everything; you only say what is likely.

The columns:
{wrap_untrusted(json.dumps(said, ensure_ascii=False), source_label="columns")}

The open questions, each with the only answers it can have:
{chr(10).join(lines) or "none"}

Reply with one JSON object and nothing else:
{{"choices": {{"q1": "a"}}, "roles": {{"c1": "amount"}}, "pairs": [["c1", "v1", "v2"]]}}
- choices: for a question whose answer is likely. Leave out the others.
- roles: what a column is, one of: {", ".join(f"{k} ({v})" for k, v in ROLES.items())}.
- pairs: two listed values of one column that mean the same thing, first the one to change, then the one to keep. Only when you are sure. At most {MOST_PAIRS}.
Use only the ids given above. Anything else is thrown away."""
    return gate.says(text, *((gate.COLUMNS, gate.VALUES) if standard else (gate.COLUMNS,))), Asked(questions, kinds, values)


# ── what comes back ──────────────────────────────────────────────────────────

def _json(raw: str) -> dict:
    start, end = raw.find("{"), raw.rfind("}")
    try:
        got = json.loads(raw[start:end + 1]) if 0 <= start < end else {}
    except (ValueError, RecursionError):
        return {}
    return got if isinstance(got, dict) else {}


def understood(raw: str, asked: Asked) -> dict:
    """{"choices": {question: key}, "roles": {column: role}, "pairs": [[column, from, to]]}, with nothing in it that was not offered."""
    got = _json((raw or "")[:LONGEST_REPLY])
    part = lambda name, kind: got[name] if isinstance(got.get(name), kind) else kind()
    choices, roles, pairs = {}, {}, []
    for q, a in part("choices", dict).items():
        if q in asked.questions and isinstance(a, str) and a in asked.questions[q][1]:
            choices[asked.questions[q][0]] = asked.questions[q][1][a]
    for c, role in part("roles", dict).items():
        if c in asked.columns and isinstance(role, str) and role in ROLES:
            roles[asked.columns[c]] = role
    for p in part("pairs", list):
        if not (isinstance(p, list) and len(p) == 3 and all(isinstance(x, str) for x in p)) or len(pairs) == MOST_PAIRS:
            continue
        there = asked.values.get(p[0], {})
        if p[1] in there and p[2] in there and there[p[1]] != there[p[2]] and not any(there[p[1]] in (f, t) or f == there[p[2]] for c, f, t in pairs if c == asked.columns[p[0]]):
            pairs.append([asked.columns[p[0]], there[p[1]], there[p[2]]])             # no value is changed twice, and none that others are changed to
    return {"choices": choices, "roles": roles, "pairs": pairs}
