"""
clean_apply.py - runs a list of operations on the raw text of a file, always from the beginning (section 8 of docs/design/cleaning-engine.md).

    run(text table, ops) -> Result: the cleaned table, what each operation did, and the rows that were set aside

Nothing in here decides anything, and nothing has a way to write to the raw file. Most operations depend only on the text of a cell, so they run
once for each different text. clean_check.py computes the same a second time and must not import this file.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from decimal import Decimal
from typing import Iterable, NamedTuple, Optional

import numpy as np
import pandas as pd

from data_cleaning import date_text, number_text
from data_cleaning.clean_ops import ROW, UNITS, Effect, Op, cell_text, cells_digest, family, in_order, pair_hash, side_name, total

TEXT, NUMBER, DATE, YES_NO = "text", "number", "date", "yes_no"
_NUMERIC_DATE = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?:[ T]+(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?:\s*([AaPp])\.?[Mm]\.?)?)?")
_STAMP = re.compile(r"(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2})(?::(\d{2}))?\s?(?:[Zz]|[+-]\d{2}:?\d{2})?")
_UNIT = re.compile(r"(.*?\d)\s*([A-Za-z]+)")


class CannotRun(ValueError):
    """The operation does not fit the table. str(e) is written for the user. `op_id`: which operation, when it was one of a list."""
    op_id = ""


class Column(NamedTuple):
    kind: str
    values: np.ndarray          # text: str, "" for blank. number: float, nan. date: datetime64[ns], NaT. yes_no: True, False, None


class Result(NamedTuple):
    columns: dict               # {name: Column}
    rows: np.ndarray            # the raw row of every row, rising
    effects: dict               # {op id: Effect}
    aside: list                 # [(raw row, reason)]
    sides: dict                 # {name: the column with its unread texts}
    marks: list                 # [(raw row, reason)]

    def frame(self) -> pd.DataFrame:
        return frame(self)


# ── one text ─────────────────────────────────────────────────────────────────

def number(text: str, p: dict) -> Optional[float]:
    t = text.strip()
    if t in p["zero"]:
        return 0.0
    if t in p["unread"]:
        return None
    cell = number_text.read_cell(t)
    if cell is None or (value := cell.value(p["decimal"])) is None:
        return None
    if cell.currency not in ("", p["currency"]) or (cell.percent and not p["percent"]) or (cell.scale != 1 and not p["words"]):
        return None
    return float(value) + 0.0               # never -0.0


_OFFSET = re.compile(r"\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s?(?:[Zz]|[+-]\d{2}:?\d{2})")


def more_than_a_date(text: str) -> bool:
    """Whether the text says something that a column of dates cannot hold: an offset, or parts of a microsecond. It then stays beside the date."""
    t = " ".join(text.split())
    return bool(_OFFSET.search(t)) or date_text.fraction(t)[2]


def date(text: str, p: dict) -> Optional[pd.Timestamp]:
    t, micro, _ = date_text.fraction(" ".join(text.split()))
    found = _date(t, p)
    return found + pd.Timedelta(microseconds=micro) if micro and found is not None else found


def _date(t: str, p: dict) -> Optional[pd.Timestamp]:
    years = (p["first_year"] + date_text.MAX_YEAR_SPREAD, p["first_year"] + 99 - date_text.MAX_YEAR_SPREAD) if p["first_year"] else ()
    if m := _NUMERIC_DATE.fullmatch(t):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        if p["order"] == "none" and a != b:
            return None
        if len(m[3]) == 2:
            if not years:
                return None
            y = date_text.two_digit_year(y, years)
        clock = date_text.clock_of(m.groups()[3:])
        day, month = (b, a) if p["order"] == "month" else (a, b)
        return date_text._stamp(y, month, day, *clock) if clock and y else None
    if not years and _two_digits(t):
        return None
    kind, stamp, month, two = date_text.classify(t, years)
    if kind in (date_text.FULL, date_text.MONTH):
        return stamp
    if kind == date_text.TWO_DIGIT:
        return date_text._stamp(date_text.two_digit_year(two, years), month) if p["month_year"] and years else None
    if m := _STAMP.fullmatch(t):                    # 2026-03-05T10:00:00+05:30 is the local day and time as written
        return date_text._stamp(*(int(x) for x in m.groups(default="0")))
    return None


def _two_digits(t: str) -> bool:
    """Whether the year of a date with the name of a month has two digits."""
    m = date_text._DAY_NAME_YEAR.match(t)
    return bool(m and len(m.group(3)) == 2) or bool(date_text._NAME_APOSTROPHE.match(t))


def measure(text: str, p: dict) -> Optional[float]:
    m = _UNIT.fullmatch(text.strip())
    if m:
        cell, unit = number_text.read_cell(m[1]), m[2]
        unit = unit if unit in p["units"] else unit.lower()
    else:
        cell, unit = number_text.read_cell(text), p["to"]
    if cell is None or cell.point is None or cell.currency or cell.percent or (unit not in p["units"] and unit != p["to"]):
        return None
    sizes = UNITS[family(p["to"])]
    return float(cell.point * Decimal(sizes[unit]) / Decimal(sizes[p["to"]])) + 0.0


# ── columns ──────────────────────────────────────────────────────────────────

def _distinct(values: np.ndarray):
    codes, uniques = pd.factorize(values, use_na_sentinel=False)
    return codes, uniques


def _texts(c: Column):
    codes, uniques = _distinct(c.values)
    if c.kind == NUMBER:
        return codes, [cell_text(u) for u in uniques.tolist()]
    return codes, [cell_text(u) if not isinstance(u, np.datetime64) else cell_text(pd.Timestamp(u)) for u in uniques]


def _mapped(values: np.ndarray, f, kind: str) -> Column:
    """f once for each different text."""
    codes, uniques = _distinct(values)
    done = [f(u) for u in uniques]
    if kind == NUMBER:
        done = np.array([math.nan if v is None else v for v in done], dtype=float)
    elif kind == DATE:
        done = np.array([np.datetime64("NaT") if v is None else v.to_datetime64() for v in done], dtype="datetime64[ns]")
    else:
        keep, done = done, np.empty(len(uniques), dtype=object)
        done[:] = keep
    return Column(kind, done[codes] if len(uniques) else done)


def _blank(c: Column) -> np.ndarray:
    if c.kind == TEXT:
        return c.values == ""
    return pd.isna(c.values)


def _filled_sum(c: Column) -> Optional[str]:
    return total(c.values[~np.isnan(c.values)].tolist()) if c.kind == NUMBER else None


def _compared(before: Column, after: Column, rows: np.ndarray):
    """-> (which cells changed, their pair hashes, blanks added, different values before and after)"""
    (bc, bt), (ac, at) = _texts(before), _texts(after)
    both, inverse = np.unique(bc.astype(np.int64) * max(len(at), 1) + ac, return_inverse=True)
    pairs = [(bt[k // max(len(at), 1)], at[k % max(len(at), 1)]) for k in both.tolist()]
    differs = np.array([a != b for a, b in pairs], dtype=bool)
    hashes = np.frombuffer(b"".join(pair_hash(a, b) for a, b in pairs), dtype="S8") if pairs else np.empty(0, dtype="S8")
    emptied = np.array([a != "" and b == "" for a, b in pairs], dtype=bool)
    changed = differs[inverse] if len(pairs) else np.zeros(0, dtype=bool)
    return changed, hashes[inverse[changed]].tobytes(), int(emptied[inverse].sum()) if len(pairs) else 0, len(set(bt) - {""}), len(set(at) - {""})


class _State:
    def __init__(self, columns: dict):
        self.columns = columns
        self.file = {n: c.values for n, c in columns.items()}               # the texts as they came, for what is about the rows of the file
        self.rows = np.arange(len(next(iter(columns.values())).values) if columns else 0, dtype=np.int64)
        self.sides, self.aside, self.marks, self.effects = {}, [], [], {}
        self.count = True               # work out the effect of each operation

    def get(self, name: str) -> Column:
        if name not in self.columns:
            raise CannotRun(f"There is no column `{name}`.")
        return self.columns[name]

    def put(self, op: Op, new: dict, unread: int = 0) -> None:
        """The columns that one operation gives, and its exact effect."""
        if not self.count:
            self.columns.update(new)
            return
        parts, changed, blanks, seen = [], 0, 0, (None, None)
        for name, after in new.items():
            before = self.columns.get(name) or Column(TEXT, np.full(len(self.rows), "", dtype=object))
            which, hashes, emptied, *distinct = _compared(before, after, self.rows)
            changed, blanks, seen = changed + int(which.sum()), blanks + emptied, distinct
            parts.append((name, self.rows[which].astype("<i8").tobytes(), hashes))
        one = len(new) == 1 or op.name == "split_currency"
        first = next(iter(new))
        was = self.columns.get(first)
        self.effects[op.id] = Effect(changed, blanks, 0, unread, seen[0] if len(new) == 1 else None, seen[1] if len(new) == 1 else None,
                                     _filled_sum(was) if one and was else None, _filled_sum(new[first]) if one else None, cells_digest(parts))
        self.columns.update(new)

    def where(self, parts: list) -> np.ndarray:
        """The rows for which all comparisons are true. A comparison with a blank is false."""
        hit = np.ones(len(self.rows), dtype=bool)
        for c in parts:
            if c["column"] == ROW:
                hit &= np.isin(self.rows, c["value"])
                continue
            col = self.get(c["column"])
            blank = _blank(col)
            if c["op"] in ("blank", "filled"):
                hit &= blank if c["op"] == "blank" else ~blank
                continue
            hit &= ~blank & _test(col, c["op"], c["value"])
        return hit

    def take_out(self, op: Op, gone: np.ndarray, reason: str) -> None:
        out = self.rows[gone]
        self.effects[op.id] = Effect(aside=len(out), cells=cells_digest([("", out.astype("<i8").tobytes(), b"")]))
        self.aside += [(int(r), reason) for r in out]
        self.rows = self.rows[~gone]
        self.columns = {n: Column(c.kind, c.values[~gone]) for n, c in self.columns.items()}


def _as(kind: str, v):
    """A value of a parameter as the column holds it."""
    if kind == NUMBER:
        if isinstance(v, str):
            raise CannotRun("A column of numbers is compared with a number.")
        return float(v)
    if kind == DATE:
        try:
            return pd.Timestamp(str(v)).to_datetime64().astype("datetime64[ns]")
        except ValueError:
            raise CannotRun("A column of dates is compared with a date.") from None
    if kind == YES_NO:
        return str(v).lower() == "true"
    return str(v)


def _test(c: Column, op: str, value) -> np.ndarray:
    if op == "in":
        return np.isin(c.values, np.array([_as(c.kind, v) for v in value], dtype=c.values.dtype)) if c.kind != TEXT else pd.Series(c.values).isin([str(v) for v in value]).to_numpy()
    if op in ("=", "!="):
        same = c.values == _as(c.kind, value)
        return same if op == "=" else ~same
    if c.kind not in (NUMBER, DATE):
        raise CannotRun("Only numbers and dates can be larger or smaller.")
    v = _as(c.kind, value)
    with np.errstate(invalid="ignore"):
        return {"<": c.values < v, "<=": c.values <= v, ">": c.values > v, ">=": c.values >= v}[op]


# ── the operations ───────────────────────────────────────────────────────────

def _filled(values: np.ndarray) -> np.ndarray:
    codes, uniques = _distinct(values)
    return np.array([bool(t.strip()) for t in uniques], dtype=bool)[codes] if len(uniques) else np.zeros(0, dtype=bool)


def _typed(s: _State, op: Op, f, kind: str, more=None) -> None:
    """`more(text)`: whether a text that was read says more than its value. It is kept beside the column, like one that was not read."""
    name, = op.columns
    raw = s.get(name)
    if raw.kind != TEXT:
        raise CannotRun(f"`{name}` is not text any more.")
    after = _mapped(raw.values, f, kind)
    lost = _filled(raw.values) & _blank(after)
    s.put(op, {name: after}, int(lost.sum()))
    if more is not None:
        codes, uniques = _distinct(raw.values)
        lost |= np.array([more(t) for t in uniques], dtype=bool)[codes] if len(uniques) else lost
    if lost.any():
        side = side_name(name, s.columns)
        s.sides[name] = side
        s.columns[side] = Column(TEXT, np.where(lost, raw.values, ""))


def _text_only(s: _State, op: Op) -> Column:
    c = s.get(op.columns[0])
    if c.kind != TEXT:
        raise CannotRun(f"`{op.columns[0]}` is not text.")
    return c


def _trim(s, op):
    s.put(op, {op.columns[0]: _mapped(_text_only(s, op).values, str.strip, TEXT)})


def _set_blank(s, op):
    tokens = set(op.params["tokens"])
    s.put(op, {op.columns[0]: _mapped(_text_only(s, op).values, lambda t: "" if t in tokens else t, TEXT)})


def _keep_text(s, op):
    s.put(op, {op.columns[0]: _text_only(s, op)})


def _yes_no(s, op):
    yes, no = set(op.params["yes"]), set(op.params["no"])
    _typed(s, op, lambda t: True if t.strip() in yes else False if t.strip() in no else None, YES_NO)


def _numbers(s, op):
    p = {**op.params, "zero": frozenset(op.params["zero"]), "unread": frozenset(op.params["unread"])}
    _typed(s, op, lambda t: number(t, p), NUMBER)


def _split_currency(s, op):
    name, = op.columns
    raw = _text_only(s, op)
    cells = lambda t: number_text.read_cell(t.strip())
    good = lambda t: (c := cells(t)) is not None and c.value(op.params["decimal"]) is not None and c.scale == 1 and not c.percent
    amount = _mapped(raw.values, lambda t: float(cells(t).value(op.params["decimal"])) + 0.0 if good(t) else None, NUMBER)
    code = _mapped(raw.values, lambda t: cells(t).currency if good(t) else "", TEXT)
    new, k = f"{name}_currency", 2
    while new in s.columns:
        new, k = f"{name}_currency_{k}", k + 1
    lost = _filled(raw.values) & np.isnan(amount.values)
    s.put(op, {name: amount, new: code}, int(lost.sum()))
    if lost.any():
        s.sides[name] = side = side_name(name, s.columns)
        s.columns[side] = Column(TEXT, np.where(lost, raw.values, ""))


def _pad(s, op):
    width = op.params["width"]
    s.put(op, {op.columns[0]: _mapped(_text_only(s, op).values, lambda t: t.rjust(width, "0") if re.fullmatch(r"[0-9]+", t) else t, TEXT)})


def _map(s, op):
    m = op.params["mapping"]
    s.put(op, {op.columns[0]: _mapped(_text_only(s, op).values, lambda t: m.get(t, t), TEXT)})


def _scale(s, op):
    c, factor = s.get(op.columns[0]), Decimal(op.params["factor"])
    if c.kind != NUMBER:
        raise CannotRun(f"`{op.columns[0]}` is not a column of numbers.")
    hit = s.where(op.params["where"]) & ~np.isnan(c.values)
    values = c.values.copy()
    values[hit] = [float(Decimal(repr(v)) * factor) for v in values[hit].tolist()]
    s.put(op, {op.columns[0]: Column(NUMBER, values)})


def _blank_cells(s, op):
    c = s.get(op.columns[0])
    values = c.values.copy()
    values[s.where(op.params["where"])] = {TEXT: "", NUMBER: np.nan, DATE: np.datetime64("NaT")}.get(c.kind)
    s.put(op, {op.columns[0]: Column(c.kind, values)})


def _swap(s, op):
    a, b = (s.get(n) for n in op.columns)
    if a.kind != b.kind:
        raise CannotRun("Only two columns of one kind can be exchanged.")
    hit = s.where(op.params["where"])
    s.put(op, {op.columns[0]: Column(a.kind, np.where(hit, b.values, a.values)), op.columns[1]: Column(b.kind, np.where(hit, a.values, b.values))})


def _set_aside(s, op):
    s.take_out(op, s.where(op.params["where"]), op.params["reason"])


def _copies(s, op):
    """Copies are rows with the same text in the file, as the card counted them. Two texts that are read as one number are two rows."""
    names = list(op.columns) or list(s.file)
    if missing := [n for n in names if n not in s.file]:
        raise CannotRun(f"There is no column `{missing[0]}` in the file.")
    codes = pd.DataFrame({i: _distinct(s.file[n][s.rows])[0] for i, n in enumerate(names)})
    s.take_out(op, codes.duplicated(keep=op.params["keep"]).to_numpy(), "copy")


def _fill(s, op):
    name, = op.columns
    c = s.get(name)
    empty, values = _blank(c), c.values.copy()
    if "value" in op.params:
        values[empty] = _as(c.kind, op.params["value"])
        return s.put(op, {name: Column(c.kind, values)})
    rule = op.params["rule"]
    source = [s.get(n) for n in rule["from"]]
    if rule["kind"] == "same_as_others":
        key = source[0]
        usable = ~empty & ~_blank(key)
        seen = pd.DataFrame({"k": key.values[usable], "v": values[usable]}).drop_duplicates()
        one = seen[~seen["k"].duplicated(keep=False)].set_index("k")["v"]
        hit = empty & pd.Series(key.values).isin(one.index).to_numpy()
        if hit.any():
            values[hit] = pd.Series(key.values[hit]).map(one).to_numpy()
        return s.put(op, {name: Column(c.kind, values)})
    if c.kind != NUMBER or any(x.kind != NUMBER for x in source):
        raise CannotRun("This rule needs columns of numbers.")
    places = max((len(cell_text(v).partition(".")[2]) for v in set(values[~empty].tolist())), default=0)
    hit = empty & ~np.isnan(source[0].values) & ~np.isnan(source[1].values)
    values[hit] = [_by_rule(rule["kind"], a, b, places) for a, b in zip(source[0].values[hit].tolist(), source[1].values[hit].tolist())]
    s.put(op, {name: Column(NUMBER, values)})


def _by_rule(kind: str, a: float, b: float, places: int) -> float:
    x, y = Decimal(repr(a)), Decimal(repr(b))
    return float(round({"product": x * y, "sum": x + y, "difference": x - y}[kind], places))


def _flag(s, op):
    hit = s.rows[s.where(op.params["where"])]
    s.marks += [(int(r), op.params["reason"]) for r in hit]
    s.effects[op.id] = Effect(cells=cells_digest([("", hit.astype("<i8").tobytes(), b"")]))


_RUN = {"trim": _trim, "set_blank": _set_blank, "keep_text": _keep_text, "parse_number": lambda s, op: _numbers(s, op),
        "parse_date": lambda s, op: _typed(s, op, lambda t: date(t, op.params), DATE, more_than_a_date), "parse_bool": _yes_no, "split_currency": _split_currency,
        "convert_unit": lambda s, op: _typed(s, op, lambda t: measure(t, op.params), NUMBER), "pad_left": _pad, "map_values": _map, "scale": _scale, "swap_columns": _swap, "blank_cells": _blank_cells,
        "set_aside_rows": _set_aside, "drop_copies": _copies, "fill": _fill, "flag": _flag}


def run_columns(cells: dict, ops: Iterable[Op], count: bool = True) -> Result:
    """The operations on some columns of text alone, to see what they would do there. {name: texts}. `count`: False when nobody asks for their effects."""
    s = _State({n: Column(TEXT, c) for n, c in cells.items()})
    s.count = count
    for op in in_order(ops):
        _RUN[op.name](s, op)
    return Result(s.columns, s.rows, s.effects, s.aside, s.sides, s.marks)


def run(table, ops: Iterable[Op], watch=None) -> Result:
    """`table`: a text_table.TextTable, read with the use_layout of the list. `watch(op, the columns and rows before it, the state after it)`: for the audit trail."""
    ordered = in_order(ops)
    names = next((o.params["names"] for o in ordered if o.name == "name_columns"), None) or table.names
    if len(names) != len(table.cells):
        raise CannotRun(f"The list names {len(names)} columns, and the file has {len(table.cells)}.")
    s = _State({n: Column(TEXT, c) for n, c in zip(names, table.cells)})
    for op in ordered:
        if op.name == "use_layout":
            s.effects[op.id] = Effect(aside=len(table.aside), cells=cells_digest([("", np.array([a[0] for a in table.aside], dtype="<i8").tobytes(), b"")]))
        elif op.name == "name_columns":
            s.effects[op.id] = Effect(changed=sum(a != b for a, b in zip(names, table.names)))
        else:
            columns, rows = dict(s.columns), s.rows
            try:
                _RUN[op.name](s, op)
            except CannotRun as e:
                e.op_id = op.id
                raise
            if watch is not None:
                watch(op, columns, rows, s)
    return Result(s.columns, s.rows, s.effects, s.aside, s.sides, s.marks)


def frame(result: Result) -> pd.DataFrame:
    """As the rest of the app uses it: whole numbers without a blank are integers, a blank text is missing."""
    out = {}
    for name, c in result.columns.items():
        if c.kind == NUMBER:
            whole = len(c.values) and not np.isnan(c.values).any() and (np.abs(c.values) < 2 ** 53).all() and (c.values == np.floor(c.values)).all()
            out[name] = c.values.astype(np.int64) if whole else c.values
        elif c.kind == YES_NO:
            out[name] = c.values.astype(bool) if not _blank(c).any() else pd.Series(c.values, dtype=object)
        elif c.kind == TEXT:
            out[name] = pd.Series(np.where(c.values == "", None, c.values), dtype="str")
        else:
            out[name] = c.values
    return pd.DataFrame(out)


def counted(values: np.ndarray) -> Counter:
    """How often each different text is there, without blanks and without the spaces around it."""
    codes, uniques = _distinct(values)
    out: Counter = Counter()
    for text, n in zip(uniques, np.bincount(codes, minlength=len(uniques)).tolist()):
        if text.strip():
            out[text.strip()] += n
    return out
