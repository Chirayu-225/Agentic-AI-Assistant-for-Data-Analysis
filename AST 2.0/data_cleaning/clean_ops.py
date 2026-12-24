"""
clean_ops.py - the closed list of what cleaning may do to a table (section 5 of docs/design/cleaning-engine.md).

A cleaned table is always "the raw file + a list of operations". An operation is data: a name from this file, the columns it is about, and
checked parameters. There is no free expression and no code in it. A person can always see it as a sentence.

    Op(name, columns, params)       refused when anything is unknown, missing or of the wrong kind
    Op.version                      the number of what it means. When the code of an operation changes its result, the number goes up
    in_order(ops)                   the one order in which a list runs, whatever the order of approval
    digest(ops)                     the same for the same list
    Effect                          exactly what an operation did: too little is as wrong as too much

The code that applies operations (clean_apply.py) and the code that checks it (clean_check.py) share this file and nothing else.
Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Optional

ROW = "#row"                    # the place of a row in the raw table, from 0, for a condition that is true for one file only
SIDE = "_original"              # beside a column: the text that could not be read
MAX_LIST = 100_000              # values in one parameter
MAX_ROWS = 1_000_000            # rows named one by one
MAX_TEXT = 1000

# {name: (version, phase)}. The phases run in this order: layout, blanks, types, values, rows, fills, marks
LAYOUT, BLANKS, TYPES, VALUES, ROWS, FILLS, MARKS = range(7)
OPERATIONS = {"use_layout": (1, LAYOUT), "name_columns": (1, LAYOUT), "trim": (1, BLANKS), "set_blank": (1, BLANKS), "keep_text": (1, TYPES), "parse_number": (1, TYPES), "parse_date": (1, TYPES),
              "parse_bool": (1, TYPES), "split_currency": (1, TYPES), "convert_unit": (1, TYPES), "pad_left": (1, VALUES), "map_values": (1, VALUES), "scale": (1, VALUES), "swap_columns": (1, VALUES), "blank_cells": (1, VALUES),
              "set_aside_rows": (1, ROWS), "drop_copies": (2, ROWS), "fill": (1, FILLS), "flag": (1, MARKS)}
ONE_TYPE = {"keep_text", "parse_number", "parse_date", "parse_bool", "split_currency", "convert_unit"}      # a column gets one of them
NEVER_ALONE = {"scale", "drop_copies", "swap_columns", "fill", "pad_left", "convert_unit", "blank_cells"}                  # these always need a person
FACTORS = ("0.001", "0.01", "0.1", "10", "100", "1000")
COMPARISONS = ("=", "!=", "<", "<=", ">", ">=", "in", "blank", "filled")
REASONS = ("total_row", "footer_note", "repeated_header", "extra_field", "possible_shift", "not_data", "copy", "impossible_value")

# One family for each kind of measure, with the size of each unit in the first one. Never from one family to another.
UNITS = {"weight": {"g": "1", "mg": "0.001", "kg": "1000", "lb": "453.59237", "lbs": "453.59237", "oz": "28.349523125"},
         "length": {"m": "1", "mm": "0.001", "cm": "0.01", "km": "1000", "in": "0.0254", "ft": "0.3048", "mi": "1609.344"},
         "volume": {"l": "1", "ml": "0.001", "cl": "0.01"},
         "time": {"s": "1", "min": "60", "h": "3600", "hrs": "3600"},
         "data": {"kb": "1", "mb": "1000", "gb": "1000000", "tb": "1000000000"}}


def family(unit: str) -> Optional[str]:
    return next((f for f, units in UNITS.items() if unit in units), None)


class Invalid(ValueError):
    """str(e) says what is wrong with an operation."""


def _text(v: Any, what: str, empty: bool = False) -> str:
    if not isinstance(v, str) or len(v) > MAX_TEXT or (not v and not empty):
        raise Invalid(f"{what} must be a text")
    return v


def _whole(v: Any, what: str, low: int, high: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
        raise Invalid(f"{what} must be a whole number from {low} to {high}")
    return v


def _one_of(v: Any, what: str, allowed: Iterable) -> Any:
    if isinstance(v, (list, dict)) or v not in allowed or type(v) not in {type(a) for a in allowed}:
        raise Invalid(f"{what} must be one of {', '.join(map(str, allowed))}")
    return v


def _texts(v: Any, what: str, least: int = 1) -> list:
    if not isinstance(v, (list, tuple)) or not least <= len(v) <= MAX_LIST or len(set(map(str, v))) != len(v):
        raise Invalid(f"{what} must be a list of different texts")
    return sorted(_text(x, what, empty=False) for x in v)


def _value(v: Any, what: str) -> Any:
    if isinstance(v, bool) or not isinstance(v, (str, int, float)) or (isinstance(v, float) and not math.isfinite(v)):
        raise Invalid(f"{what} must be a text or a number")
    return _text(v, what) if isinstance(v, str) else v


def condition(where: Any) -> list:
    """A list of {column, op, value}, all of them true. Nothing else can be said here."""
    if not isinstance(where, (list, tuple)) or not 1 <= len(where) <= 10:
        raise Invalid("a condition is a list of one to ten comparisons")
    out = []
    for part in where:
        if not isinstance(part, dict) or set(part) - {"column", "op", "value"} or "column" not in part:
            raise Invalid("a comparison has a column, an op and a value")
        column, op = _text(part["column"], "the column of a condition"), _one_of(part.get("op"), "the comparison", COMPARISONS)
        if op in ("blank", "filled"):
            if "value" in part or column == ROW:
                raise Invalid(f"'{op}' takes no value")
            out.append({"column": column, "op": op})
            continue
        if "value" not in part:
            raise Invalid(f"'{op}' needs a value")
        value = part["value"]
        if column == ROW:
            if op != "in" or not isinstance(value, (list, tuple)) or not value or len(value) > MAX_ROWS:
                raise Invalid("rows are named by a list")
            value = sorted({_whole(x, "a row", 0, 10 ** 9) for x in value})
        elif op == "in":
            if not isinstance(value, (list, tuple)) or not value or len(value) > MAX_LIST:
                raise Invalid("'in' needs a list")
            value = sorted({_value(x, "a value") for x in value}, key=lambda x: (isinstance(x, str), x))
        else:
            value = _value(value, "a value")
        out.append({"column": column, "op": op, "value": value})
    return out


def _params(name: str, columns: tuple, given: Any) -> dict:
    if not isinstance(given, dict):
        raise Invalid("the parameters must be an object")
    p, out = dict(given), {}

    def take(key, check, *more, default=None, needed=False):
        if key in p:
            out[key] = check(p.pop(key), f"{name}.{key}", *more)
        elif needed:
            raise Invalid(f"{name} needs {key}")
        elif default is not None:
            out[key] = default

    yes = lambda v, what: _one_of(v, what, (True, False))
    if name == "use_layout":
        take("sheet", _text, True, default="")
        take("delimiter", _one_of, (",", ";", "\t", "|", ""), default="")
        take("encoding", _text, True, default="")
        take("header", _whole, 0, 10 ** 6, needed=True)             # the line of the names, 0 when there is none
        take("aside", _one_of, ("structure@1", ""), default="structure@1")
    elif name == "name_columns":
        names = p.pop("names", None)
        if not isinstance(names, (list, tuple)) or not names or len({str(n).casefold() for n in names}) != len(names):
            raise Invalid("name_columns needs a different name for each column")
        out["names"] = [_text(n, "a name") for n in names]
    elif name == "set_blank":
        take("tokens", _texts, needed=True)
    elif name == "parse_number":
        take("decimal", _one_of, (".", ","), needed=True)
        take("currency", _text, True, default="")
        take("percent", yes, default=False)
        take("words", yes, default=False)                           # "1.2 lakh"
        take("zero", _texts, 0, default=[])                            # texts that stand for 0
        take("unread", _texts, 0, default=[])                          # numbers with two readings: they wait beside the column
    elif name == "parse_date":
        take("order", _one_of, ("day", "month", "none"), needed=True)      # none: no value needs it
        take("first_year", lambda v, what: 0 if v == 0 and v is not False else _whole(v, what, 1800, 2100), default=0)           # two digits are a year of the hundred years from this one. 0: not read
        take("month_year", yes, default=False)                      # May-25 is May 2025
    elif name == "parse_bool":
        take("yes", _texts, needed=True)
        take("no", _texts, needed=True)
        if set(out["yes"]) & set(out["no"]):
            raise Invalid("a text cannot be yes and no")
    elif name == "split_currency":
        take("decimal", _one_of, (".", ","), needed=True)
    elif name == "convert_unit":
        take("to", _text, needed=True)
        take("units", _texts, needed=True)
        kinds = {family(u) for u in [out["to"], *out["units"]]}
        if None in kinds or len(kinds) != 1:
            raise Invalid("convert_unit works inside one family of units")
    elif name == "scale":
        take("factor", _one_of, FACTORS, needed=True)
        out["where"] = condition(p.pop("where", None))
    elif name == "pad_left":
        take("width", _whole, 2, 40, needed=True)
        take("character", _one_of, ("0",), default="0")
    elif name == "map_values":
        m = p.pop("mapping", None)
        if not isinstance(m, dict) or not 1 <= len(m) <= MAX_LIST or set(m) & set(m.values()):
            raise Invalid("map_values needs a mapping from old values to new ones, and no new one may be an old one too")
        out["mapping"] = {_text(k, "an old value"): _text(m[k], "a new value") for k in sorted(m)}
    elif name == "blank_cells":
        out["where"] = condition(p.pop("where", None))
    elif name == "swap_columns":
        out["where"] = condition(p.pop("where", None))
        if len(columns) != 2 or columns[0] == columns[1]:
            raise Invalid("swap_columns needs two columns")
    elif name == "set_aside_rows":
        out["where"] = condition(p.pop("where", None))
        take("reason", _one_of, REASONS, needed=True)
    elif name == "drop_copies":
        take("keep", _one_of, ("first", "last"), default="first")
    elif name == "fill":
        if ("value" in p) == ("rule" in p):
            raise Invalid("fill needs a value or a rule")
        take("value", _value)
        if "rule" in p:
            rule = p.pop("rule")
            if not isinstance(rule, dict) or set(rule) != {"kind", "from"} or rule["kind"] not in ("product", "sum", "difference", "same_as_others"):
                raise Invalid("a rule of fill has a kind and the columns it uses")
            source = rule["from"]
            if not isinstance(source, (list, tuple)) or len(source) != (1 if rule["kind"] == "same_as_others" else 2) or set(source) & set(columns):
                raise Invalid("the rule uses other columns than the one it fills")
            out["rule"] = {"kind": rule["kind"], "from": [_text(c, "a column") for c in source]}
    elif name == "flag":
        out["where"] = condition(p.pop("where", None))
        take("reason", _text, needed=True)
    if p:
        raise Invalid(f"{name} does not know {', '.join(sorted(map(str, p)))}")
    return out


_NO_COLUMN = {"use_layout", "name_columns", "set_aside_rows"}


@dataclass(frozen=True)
class Op:
    name: str
    columns: tuple = ()
    params: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.name not in OPERATIONS:
            raise Invalid(f"there is no operation {str(self.name)[:40]!r}")
        columns = tuple(_text(c, "a column") for c in self.columns)
        if self.name in _NO_COLUMN and columns:
            raise Invalid(f"{self.name} is about the whole table")
        if self.name not in _NO_COLUMN and self.name not in ("swap_columns", "drop_copies", "flag") and len(columns) != 1:
            raise Invalid(f"{self.name} is about one column")
        object.__setattr__(self, "columns", columns)
        object.__setattr__(self, "params", _params(self.name, columns, self.params))

    @property
    def version(self) -> int:
        return OPERATIONS[self.name][0]

    @property
    def phase(self) -> int:
        return OPERATIONS[self.name][1]

    @property
    def id(self) -> str:
        """The same operation has the same id in every file."""
        return hashlib.sha256(_json(self.to_dict()).encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        return {"op": self.name, "v": self.version, "columns": list(self.columns), "params": self.params}

    @classmethod
    def from_dict(cls, d: Any) -> "Op":
        """For anything that comes from outside. An operation of another version is refused: it would mean something else."""
        if not isinstance(d, dict) or set(d) != {"op", "v", "columns", "params"} or not isinstance(d["columns"], (list, tuple)) or not isinstance(d["op"], str):
            raise Invalid("an operation has a name, a version, columns and parameters")
        op = cls(d["op"], tuple(d["columns"]), d["params"])
        if d["v"] != op.version or isinstance(d["v"], bool):
            raise Invalid(f"{op.name} has version {op.version} here, not {d['v']}")
        return op

    @property
    def uses(self) -> set:
        """Every column that it reads or changes."""
        named = {c["column"] for c in self.params.get("where", ())} - {ROW}
        return set(self.columns) | named | set(self.params.get("rule", {}).get("from", ()))


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def in_order(ops: Iterable[Op]) -> list:
    """Layout, blanks, types, values, rows, fills, marks, and inside a phase by name, columns and parameters. Refuses two types for one column."""
    ordered = sorted({o.id: o for o in ops}.values(), key=lambda o: (o.phase, list(OPERATIONS).index(o.name), o.columns, _json(o.params)))
    typed: dict = {}
    for o in ordered:
        if o.name in ONE_TYPE and typed.setdefault(o.columns[0], o) is not o:
            raise Invalid(f"two operations give `{o.columns[0]}` a type")
    for name in ("use_layout", "name_columns"):
        if sum(o.name == name for o in ordered) > 1:
            raise Invalid(f"{name} can be there once")
    return ordered


def digest(ops: Iterable[Op]) -> str:
    return hashlib.sha256(_json([o.to_dict() for o in in_order(ops)]).encode()).hexdigest()


# ── what an operation did ────────────────────────────────────────────────────

@dataclass(frozen=True)
class Effect:
    """Exact numbers. Two runs that did the same have equal effects."""
    changed: int = 0                        # cells with another value than before
    blanks: int = 0                         # of these, blank now and filled before
    aside: int = 0                          # rows taken out
    unread: int = 0                         # texts kept beside the column
    distinct_before: Optional[int] = None   # for one column
    distinct_after: Optional[int] = None
    sum_before: Optional[str] = None        # as text, so nothing is rounded on the way
    sum_after: Optional[str] = None
    cells: str = ""                         # the digest of the exact set: which row, which column, from what to what

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Effect":
        return cls(**d)

    def differs(self, other: "Effect") -> list:
        """The names of what is not equal."""
        mine, theirs = self.to_dict(), other.to_dict()
        return [k for k in mine if mine[k] != theirs[k]]


def total(numbers: Iterable[float]) -> str:
    """A sum that does not depend on the order of the rows."""
    return format(math.fsum(numbers) + 0.0, ".15g")


def cell_text(v: Any) -> str:
    """One value as text, the same for equal values: 1200, 12.5, 2026-03-05, 2026-03-05T14:30:00, true, "" for a blank."""
    if v is None or v != v:
        return ""
    if isinstance(v, str):
        return v
    if hasattr(v, "item") and not hasattr(v, "isoformat"):
        v = v.item()
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)
    text = v.isoformat()
    return text[:10] if text[10:] == "T00:00:00" else text


def sentence(op: Op) -> str:
    """The operation in plain words, for the page and the audit trail. Values from the file are quoted, never bare."""
    p, on = op.params, " and ".join(f"`{c}`" for c in op.columns)
    where = lambda: _where(p["where"])
    if op.name == "use_layout":
        return ("Use the sheet “" + p["sheet"] + "”. " if p["sheet"] else "") + (f"The column names are in line {p['header']}." if p["header"] else "The file has no column names.")
    if op.name == "name_columns":
        return "Give every column its own name."
    if op.name == "trim":
        return f"Take away the spaces around the values of {on}."
    if op.name == "set_blank":
        return f"Read {_some(p['tokens'])} in {on} as blank."
    if op.name == "keep_text":
        return f"Keep {on} as text."
    if op.name == "parse_number":
        more = [f"in {p['currency']}"] if p["currency"] else []
        more += ["in percent"] if p["percent"] else []
        more += ["with a comma as decimal sign"] if p["decimal"] == "," else []
        return f"Read {on} as numbers{' ' + ', '.join(more) if more else ''}." + (f" {_some(p['zero'])} means 0." if p["zero"] else "")
    if op.name == "parse_date":
        order = {"day": ", with the day first", "month": ", with the month first", "none": ""}[p["order"]]
        return f"Read {on} as dates{order}." + (f" A year of two digits is one from {p['first_year']} to {p['first_year'] + 99}." if p["first_year"] else "")
    if op.name == "parse_bool":
        return f"Read {on} as yes ({_some(p['yes'])}) and no ({_some(p['no'])})."
    if op.name == "split_currency":
        return f"Split {on} into an amount and its currency. Nothing is converted."
    if op.name == "convert_unit":
        return f"Write {on} in {p['to']} ({_some(p['units'])} are converted)."
    if op.name == "scale":
        return f"Multiply {on} by {p['factor']} where {where()}."
    if op.name == "pad_left":
        return f"Put zeros in front of {on} until there are {p['width']} characters."
    if op.name == "map_values":
        pairs = [f"“{a}” → “{b}”" for a, b in list(p["mapping"].items())[:3]]
        return f"Write {on} the same way: {', '.join(pairs)}" + (f" and {len(p['mapping']) - 3} more." if len(p["mapping"]) > 3 else ".")
    if op.name == "blank_cells":
        return f"Leave {on} blank where {where()}."
    if op.name == "swap_columns":
        return f"Exchange {on} where {where()}."
    if op.name == "set_aside_rows":
        return f"Set aside the rows where {where()}."
    if op.name == "drop_copies":
        return f"Keep only the {p['keep']} of the rows that are equal" + (f" in {on}." if op.columns else ".")
    if op.name == "fill":
        if "value" in p:
            return f"Fill the blanks of {on} with “{p['value']}”."
        a, sign = p["rule"]["from"], {"product": "×", "sum": "+", "difference": "−"}.get(p["rule"]["kind"])
        return f"Fill the blanks of {on} with `{a[0]}` {sign} `{a[1]}`." if sign else f"Fill the blanks of {on} with the value that every other row with the same `{a[0]}` has."
    return f"Mark the rows where {where()}: {p['reason']}."


def _some(values: list) -> str:
    return ", ".join(f"“{v}”" for v in values[:4]) + (f" and {len(values) - 4} more" if len(values) > 4 else "")


def _where(parts: list) -> str:
    out = []
    for c in parts:
        if c["column"] == ROW:
            out.append(f"it is one of {len(c['value']):,} chosen rows" if len(c["value"]) > 1 else "it is the chosen row")
        elif c["op"] in ("blank", "filled"):
            out.append(f"`{c['column']}` is {c['op']}")
        elif c["op"] == "in":
            out.append(f"`{c['column']}` is {_some([str(v) for v in c['value']])}")
        else:
            out.append(f"`{c['column']}` {c['op']} {c['value']}")
    return " and ".join(out)


_SIDE = re.compile(re.escape(SIDE) + r"(_\d+)?$")


def side_name(column: str, taken: Iterable[str]) -> str:
    """Where the texts go that could not be read."""
    taken, name, k = set(taken), column + SIDE, 2
    while name in taken:
        name, k = f"{column}{SIDE}_{k}", k + 1
    return name


def pair_hash(before: str, after: str) -> bytes:
    """Eight bytes for "from this to that"."""
    return hashlib.sha256(f"{len(before)}:{before}>{after}".encode("utf-8", "surrogatepass")).digest()[:8]


def cells_digest(parts: Iterable[tuple]) -> str:
    """parts: (column, the raw rows as little-endian int64 bytes in rising order, the pair_hash of each of them)."""
    h = hashlib.sha256()
    for column, rows, pairs in parts:
        h.update(f"{len(column)}:{column}:{len(rows)}:".encode("utf-8", "surrogatepass") + rows + pairs)
    return h.hexdigest()
