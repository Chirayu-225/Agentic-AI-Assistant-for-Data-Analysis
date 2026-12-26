"""
clean_check.py - computes a cleaned table a second time and compares every cell (section 8 of docs/design/cleaning-engine.md, "Verify").

    check(data, filename, table, ops, result, promised) -> Verdict

It is given the raw file, the text table, the list of operations, what clean_apply.py made of them, and the effects that were promised when the
operations were proposed. Only "verified" lets a version be saved. "differs" and "could not check" both save nothing.

This file must not import the code that applies operations, or anything that code uses to read a value. It shares the operations themselves
(clean_ops.py) and nothing else; tests/architecture/test_package_boundaries.py holds that. So it reads numbers and dates in its own way: it looks for the digits
first and then asks whether everything around them is allowed, where number_text.py and date_text.py go from the outside in.

What it cannot show: that the operation was a good idea. That is what the approval is for.
"""
from __future__ import annotations

import csv
import datetime as dt
import decimal
import io
import re
from collections import Counter, defaultdict
from typing import Iterable, NamedTuple, Optional

from data_cleaning.clean_ops import ROW, UNITS, Effect, Op, cell_text, cells_digest, family, in_order, pair_hash, sentence, side_name, total

VERIFIED, DIFFERS, COULD_NOT = "verified", "differs", "could not check"
D = decimal.Decimal
csv.field_size_limit(1_000_000)


class Verdict(NamedTuple):
    status: str
    problems: list              # [(op id or "", sentence for the user, without a value from the file)]

    @property
    def ok(self) -> bool:
        return self.status == VERIFIED


# ── one text ─────────────────────────────────────────────────────────────────
_CORE = re.compile(r"[0-9]+\.[0-9]+[eE][+-]?[0-9]{1,2}(?![0-9])|[.,]?[0-9](?:[0-9.,' ]*[0-9])?")
_WRITTEN = {"US$": "USD", "A$": "AUD", "AU$": "AUD", "C$": "CAD", "CA$": "CAD", "S$": "SGD", "HK$": "HKD", "NZ$": "NZD", "R$": "BRL", "NT$": "TWD", "$": "$", "€": "EUR", "£": "GBP", "₹": "INR",
            "RS": "INR", "RS.": "INR", "¥": "¥", "₩": "KRW", "₺": "TRY", "₽": "RUB", "₦": "NGN", "฿": "THB", "₫": "VND", "₱": "PHP", "₪": "ILS"}
_ISO = frozenset(("AED ARS AUD BDT BGN BHD BRL CAD CHF CLP CNY COP CZK DKK EGP EUR GBP GHS HKD HRK HUF IDR ILS INR ISK JOD JPY KES KRW KWD KZT LKR MAD MXN MYR NGN "
                  "NOK NPR NZD OMR PEN PHP PKR PLN QAR RON RSD RUB SAR SEK SGD THB TND TRY TWD TZS UAH UGX USD UYU VND XAF XOF ZAR").split())
_POWERS = {"thousand": 3, "lakh": 5, "lakhs": 5, "lac": 5, "lacs": 5, "crore": 7, "crores": 7, "million": 6, "millions": 6, "mn": 6, "billion": 9, "billions": 9, "bn": 9}
_FIRST_LETTERS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12}
_MONTHS = {**_FIRST_LETTERS, **{k[:3]: v for k, v in _FIRST_LETTERS.items()}, "sept": 9}


def _digits(core: str, point: str) -> Optional[D]:
    """The number in 1,20,000.50, when its groups are right."""
    if "e" in core.lower():
        mantissa, power = core.lower().split("e")
        return D(mantissa).scaleb(int(power)) if point == "." else None
    if core.count(point) > 1:
        return None
    whole, dot, rest = core.partition(point)
    if dot and not (rest and all(c in "0123456789" for c in rest)):
        return None
    marks = {c for c in whole if c not in "0123456789"}
    if marks:
        if len(marks) > 1:
            return None
        sizes = [len(g) for g in whole.split(marks.pop())]
        thousands = 1 <= sizes[0] <= 3 and all(n == 3 for n in sizes[1:])
        lakhs = len(sizes) > 2 and 1 <= sizes[0] <= 2 and sizes[-1] == 3 and all(n == 2 for n in sizes[1:-1])
        if whole[0] == "0" or not (thousands or lakhs):
            return None
        whole = "".join(c for c in whole if c in "0123456789")
    with decimal.localcontext(prec=80):
        return D(f"{whole or 0}.{rest or 0}")


def _around(before: str, after: str) -> Optional[tuple]:
    """What stands around the digits -> (negative, currencies, percent, power of ten), or None when something else is there."""
    signs = 0
    if "(" in before or ")" in after:
        if before.count("(") != 1 or after.count(")") != 1 or ")" in before or "(" in after:
            return None
        signs += 1
    signs += before.count("-") + after.count("-")
    plus, percent = before.count("+"), after.count("%")
    if signs > 1 or plus + signs > 1 or "+" in after or percent > 1 or "%" in before:
        return None
    clean = lambda t: re.sub(r"[()+%\-]", " ", t).split()
    left, right = clean(before), clean(after)
    if len(left) > 1 or len(right) > 2:
        return None
    power, coins = 0, [w.upper() for w in left]
    for w in right:
        if w.lower().rstrip(".") in _POWERS and not power:
            power = _POWERS[w.lower().rstrip(".")]
        else:
            coins.append(w.upper())
    return bool(signs), {_WRITTEN.get(c, c if c in _ISO else None) for c in coins}, bool(percent), power


def _split(text: str) -> Optional[tuple]:
    t = text.strip().translate({0xa0: " ", 0x202f: " ", 0x2009: " ", 0x2212: "-", 0x2019: "'"})
    t = re.sub(r"(?i)(?<![a-z])rs\.(?=\s?[.0-9])", "rs ", t)            # in Rs.5 the stop belongs to the word
    found = _CORE.findall(t)
    if len(found) != 1 or len(t) > 60:
        return None
    before, _, after = t.partition(found[0])
    around = _around(before, after)
    return around and (found[0], *around)


def number(text: str, p: dict) -> Optional[float]:
    t = text.strip()
    if t in p["zero"] or t in p["unread"]:
        return 0.0 if t in p["zero"] else None
    parts = _split(t)
    if parts is None:
        return None
    core, negative, coins, percent, power = parts
    if coins - {p["currency"]} or (percent and not p["percent"]) or (power and not p["words"]):
        return None
    value = _digits(core, p["decimal"])
    return None if value is None else float(value.scaleb(power) * (-1 if negative else 1)) + 0.0


def _clock(t: str) -> tuple:
    """-> (the text without its time, (hour, minute, second, microsecond), whether an offset was written). A time that does not exist gives None."""
    m = re.search(r"(?:\s+|(?<=\d)[Tt])(\d{1,2}):(\d\d)(?::(\d\d)(?:\.(\d+))?)?(?:\s*([AaPp])\.?[Mm]\.?)?(\s?(?:[Zz]|[+-]\d\d:?\d\d))?$", t)
    if not m:
        return t, (0, 0, 0, 0), False
    h, half = int(m[1]), (m[5] or "").lower()
    if half and not 1 <= h <= 12:
        return t[:m.start()], None, False
    h = h % 12 + 12 * (half == "p") if half else h
    return t[:m.start()], (h, int(m[2]), int(m[3] or 0), int(f"{m[4] or 0:0<6}"[:6])) if h < 24 and int(m[2]) < 60 and int(m[3] or 0) < 60 else None, bool(m[6])


def says_more(text: str) -> bool:
    """An offset, or digits after the sixth of a second: a date and time cannot hold them."""
    t = " ".join(text.split())
    return _clock(t)[2] or any(d[6:].strip("0") for d in re.findall(r":\d\d\.(\d+)", t))


def date(text: str, p: dict) -> Optional[dt.datetime]:
    day_text, clock, offset = _clock(" ".join(text.split()))
    if clock is None or (offset and not re.fullmatch(r"\d{4}-\d\d-\d\d", day_text)):
        return None
    timed = day_text != " ".join(text.split())
    short = lambda n: next((y for y in range(p["first_year"], p["first_year"] + 100) if y % 100 == n), None) if p["first_year"] else None
    numbers, words = re.findall(r"\d+", day_text), re.findall(r"[A-Za-z]+", day_text)
    y = m = d = None
    if not words:
        marks = re.sub(r"\d", "", day_text)
        if any(c not in "-/." for c in marks) or len(marks) != len(numbers) - 1 or any(len(n) not in (1, 2, 4) for n in numbers) or not day_text[-1:].isdigit():
            return None
        sizes = [len(n) for n in numbers]
        if len(numbers) == 3 and sizes[0] == 4 and max(sizes[1:]) <= 2:
            y, m, d = map(int, numbers)
        elif len(numbers) == 3 and max(sizes[:2]) <= 2 and sizes[2] in (2, 4):
            a, b = int(numbers[0]), int(numbers[1])
            if p["order"] == "none" and a != b:
                return None
            d, m = (b, a) if p["order"] == "month" else (a, b)
            y = int(numbers[2]) if sizes[2] == 4 else short(int(numbers[2]))
        elif len(numbers) == 2 and not timed and sorted(sizes)[1] == 4 and sorted(sizes)[0] <= 2:
            y, m, d = (int(numbers[0]), int(numbers[1]), 1) if sizes[0] == 4 else (int(numbers[1]), int(numbers[0]), 1)
    else:
        name = [w.lower() for w in words if w.lower() in _MONTHS]
        ordinal = [w for w in words if w.lower() in ("st", "nd", "rd", "th")]
        if len(name) != 1 or len(name) + len(ordinal) != len(words) or len(ordinal) > 1:
            return None
        m, shape = _MONTHS[name[0]], re.sub(r"[A-Za-z]+", lambda w: "M" if w[0].lower() in _MONTHS else "o", re.sub(r"\d+", lambda n: str(len(n[0])), day_text))
        if re.fullmatch(r"M\.?\s+[12]o?,?\s+4", shape):
            d, y = int(numbers[0]), int(numbers[1])
        elif re.fullmatch(r"[12]o?[-\s/.]+M\.?,?[-\s/.]+[24]", shape):
            d, y = int(numbers[0]), int(numbers[1]) if len(numbers[1]) == 4 else short(int(numbers[1]))
        elif not timed and re.fullmatch(r"M\.?(?:\s*[-/,]\s*|\s+)4", shape):
            d, y = 1, int(numbers[0])
        elif not timed and re.fullmatch(r"M\.?\s*['\u2019]2", shape):
            d, y = 1, short(int(numbers[0]))
        elif not timed and re.fullmatch(r"M\.?[-\s/]+2", shape):
            d, y = 1, short(int(numbers[0])) if p["month_year"] else None
    if None in (y, m, d) or not 1678 <= y <= 2261:
        return None
    try:
        return dt.datetime(y, m, d, *clock)
    except ValueError:
        return None


def measure(text: str, p: dict) -> Optional[float]:
    t, unit = text.strip(), p["to"]
    if m := re.search(r"(?<=[0-9])\s*([A-Za-z]+)$", t):
        t, unit = t[:m.start()], next((u for u in (m[1], m[1].lower()) if u in {*p["units"], p["to"]}), None)
    parts = _split(t)
    if unit is None or parts is None or parts[2] or parts[3] or parts[4]:
        return None
    value, sizes = _digits(parts[0], "."), UNITS[family(p["to"])]
    return None if value is None else float(value * (-1 if parts[1] else 1) * D(sizes[unit]) / D(sizes[p["to"]])) + 0.0


# ── the table, as plain lists ────────────────────────────────────────────────

def _once(values: list, f) -> list:
    known: dict = {}
    return [known[v] if v in known else known.setdefault(v, f(v)) for v in values]


class _Again:
    def __init__(self, names: list, cells: list):
        self.columns = {n: list(c) for n, c in zip(names, cells)}
        self.kinds = {n: "text" for n in names}
        self.file, self.sides, self.marks = dict(self.columns), {}, []
        self.rows, self.aside, self.effects = list(range(len(cells[0]) if cells else 0)), [], {}

    def filled(self, name: str, i: int) -> bool:
        return self.columns[name][i] not in (None, "")

    def set(self, op: Op, new: dict, kinds: dict, unread: int = 0) -> None:
        parts, changed, blanks = [], 0, 0
        known: dict = {}
        for name, after in new.items():
            before = self.columns.get(name) or [""] * len(self.rows)
            rows, hashes = [], []
            for row, a, b in zip(self.rows, before, after):
                pair = (a, b, type(b))
                seen = known.get(pair)
                if seen is None:
                    x, y = cell_text(a), cell_text(b)
                    seen = known[pair] = (x != y, x != "" and y == "", pair_hash(x, y))
                if seen[0]:
                    rows.append(row)
                    hashes.append(seen[2])
                    blanks += seen[1]
            changed += len(rows)
            parts.append((name, b"".join(r.to_bytes(8, "little", signed=True) for r in rows), b"".join(hashes)))
        first, one = next(iter(new)), len(new) == 1
        different = lambda values: len({cell_text(v) for v in set(values)} - {""})
        summed = lambda values, kind: total(v for v in values if v is not None) if kind == "number" else None
        single = one or op.name == "split_currency"
        self.effects[op.id] = Effect(changed, blanks, 0, unread, different(self.columns[first]) if one else None, different(new[first]) if one else None,
                                     summed(self.columns.get(first, ()), self.kinds.get(first)) if single else None, summed(new[first], kinds[first]) if single else None, cells_digest(parts))
        self.columns.update(new)
        self.kinds.update(kinds)

    def beside(self, name: str, raw: list, after: list, more=lambda t: False) -> int:
        """The texts that were not read, and those that say more than their value. -> how many were not read"""
        too = dict(zip(raw, _once(raw, more)))
        lost = [t if t.strip() and (v is None or too[t]) else "" for t, v in zip(raw, after)]
        if any(lost):
            self.late = (side_name(name, self.columns), lost)
            self.sides[name] = self.late[0]
        return sum(1 for t, v in zip(raw, after) if t.strip() and v is None)

    def named(self, rows: list) -> frozenset:
        """The rows of a condition, looked up once for a whole table."""
        if getattr(self, "_rows_of", None) is not rows:
            self._rows_of, self._set = rows, frozenset(rows)
        return self._set

    def is_true(self, parts: list, i: int) -> bool:
        for c in parts:
            if c["column"] == ROW:
                if self.rows[i] not in self.named(c["value"]):
                    return False
                continue
            v, op, there = self.columns[c["column"]][i], c["op"], self.filled(c["column"], i)
            if op in ("blank", "filled"):
                if there != (op == "filled"):
                    return False
                continue
            kind = self.kinds[c["column"]]
            wanted = [_wanted(kind, w) for w in (c["value"] if op == "in" else [c["value"]])]
            if not there or not {"=": lambda: v == wanted[0], "in": lambda: v in wanted, "!=": lambda: v != wanted[0], "<": lambda: v < wanted[0], "<=": lambda: v <= wanted[0], ">": lambda: v > wanted[0],
                                 ">=": lambda: v >= wanted[0]}[op]():
                return False
        return True

    def without(self, op: Op, gone: set, reason: str) -> None:
        out = [self.rows[i] for i in sorted(gone)]
        self.effects[op.id] = Effect(aside=len(out), cells=cells_digest([("", b"".join(r.to_bytes(8, "little", signed=True) for r in out), b"")]))
        self.aside += [(r, reason) for r in out]
        keep = [i for i in range(len(self.rows)) if i not in gone]
        self.rows = [self.rows[i] for i in keep]
        self.columns = {n: [v[i] for i in keep] for n, v in self.columns.items()}


def _wanted(kind: str, v):
    if kind == "number":
        return float(v)
    if kind == "date":
        return dt.datetime.fromisoformat(str(v))
    return str(v).lower() == "true" if kind == "yes_no" else str(v)


def _again(s: _Again, op: Op) -> None:
    p, n = op.params, len(s.rows)
    name = op.columns[0] if op.columns else ""
    values = s.columns.get(name)
    s.late = None
    if op.name in ("parse_number", "parse_date", "parse_bool", "convert_unit"):
        p = {k: frozenset(v) if k in ("zero", "unread") else v for k, v in p.items()}
        read = {"parse_number": lambda t: number(t, p), "parse_date": lambda t: date(t, p), "convert_unit": lambda t: measure(t, p),
                "parse_bool": lambda t: {**dict.fromkeys(p["yes"], True), **dict.fromkeys(p["no"], False)}.get(t.strip())}[op.name]
        after = _once(values, read)
        s.set(op, {name: after}, {name: {"parse_date": "date", "parse_bool": "yes_no"}.get(op.name, "number")}, s.beside(name, values, after, says_more if op.name == "parse_date" else lambda t: False))
    elif op.name == "split_currency":
        def both(t):
            parts = _split(t)
            value = None if parts is None or parts[3] or parts[4] or None in parts[2] or len(parts[2]) > 1 else _digits(parts[0], p["decimal"])
            return (None, "") if value is None else (float(value * (-1 if parts[1] else 1)) + 0.0, next(iter(parts[2]), ""))
        after = _once(values, both)
        new, k = f"{name}_currency", 2
        while new in s.columns:
            new, k = f"{name}_currency_{k}", k + 1
        amounts = [a for a, _ in after]
        s.set(op, {name: amounts, new: [c for _, c in after]}, {name: "number", new: "text"}, s.beside(name, values, amounts))
        s.beside(name, values, amounts)
    elif op.name in ("trim", "set_blank", "keep_text", "pad_left", "map_values"):
        change = {"trim": lambda t: re.sub(r"\A\s+|\s+\Z", "", t), "set_blank": lambda t: "" if t in p["tokens"] else t, "keep_text": lambda t: t,
                  "pad_left": lambda t: "0" * max(p["width"] - len(t), 0) + t if t and all(c in "0123456789" for c in t) else t, "map_values": lambda t: p["mapping"][t] if t in p["mapping"] else t}[op.name]
        s.set(op, {name: _once(values, change)}, {name: "text"})
    elif op.name == "scale":
        by = D(p["factor"])
        s.set(op, {name: [float(D(repr(v)) * by) if v is not None and s.is_true(p["where"], i) else v for i, v in enumerate(values)]}, {name: "number"})
    elif op.name == "blank_cells":
        nothing = "" if s.kinds[name] == "text" else None
        s.set(op, {name: [nothing if s.is_true(p["where"], i) else v for i, v in enumerate(values)]}, {name: s.kinds[name]})
    elif op.name == "swap_columns":
        a, b = op.columns
        hit = [s.is_true(p["where"], i) for i in range(n)]
        s.set(op, {a: [y if h else x for x, y, h in zip(s.columns[a], s.columns[b], hit)], b: [x if h else y for x, y, h in zip(s.columns[a], s.columns[b], hit)]}, {a: s.kinds[a], b: s.kinds[b]})
    elif op.name == "set_aside_rows":
        s.without(op, {i for i in range(n) if s.is_true(p["where"], i)}, p["reason"])
    elif op.name == "drop_copies":
        groups = defaultdict(list)
        used = [s.file[c] for c in (op.columns or s.file)]          # the texts of the file, as the card says
        for i, r in enumerate(s.rows):
            groups[tuple(c[r] for c in used)].append(i)
        s.without(op, {i for g in groups.values() for i in (g[1:] if p["keep"] == "first" else g[:-1])}, "copy")
    elif op.name == "fill":
        s.set(op, {name: _filled(s, name, p)}, {name: s.kinds[name]})
    elif op.name == "flag":
        hit = [s.rows[i] for i in range(n) if s.is_true(p["where"], i)]
        s.effects[op.id] = Effect(cells=cells_digest([("", b"".join(r.to_bytes(8, "little", signed=True) for r in hit), b"")]))
        s.marks += [(r, p["reason"]) for r in hit]
    if s.late:
        s.columns[s.late[0]], s.kinds[s.late[0]] = s.late[1], "text"


def _filled(s: _Again, name: str, p: dict) -> list:
    values = s.columns[name]
    empty = [v in (None, "") for v in values]
    if "value" in p:
        v = _wanted(s.kinds[name], p["value"])
        return [v if e else x for x, e in zip(values, empty)]
    kind, source = p["rule"]["kind"], [s.columns[c] for c in p["rule"]["from"]]
    if kind == "same_as_others":
        seen = defaultdict(set)
        for k, v, e in zip(source[0], values, empty):
            if not e and k not in (None, ""):
                seen[k].add(v)
        return [next(iter(seen[k])) if e and len(seen.get(k, ())) == 1 else v for k, v, e in zip(source[0], values, empty)]
    places = max((len(cell_text(v).split(".")[1]) if "." in cell_text(v) else 0 for v in set(values) - {None}), default=0)
    step = D(1).scaleb(-places)

    def by_rule(a, b):
        a, b = D(repr(a)), D(repr(b))
        return float((a * b if kind == "product" else a + b if kind == "sum" else a - b).quantize(step, rounding=decimal.ROUND_HALF_EVEN))
    return [by_rule(a, b) if e and a is not None and b is not None else v for v, e, a, b in zip(values, empty, *source)]


# ── the comparison ───────────────────────────────────────────────────────────

def _plain(column) -> list:
    """The values of a Column of the result as this file holds them."""
    if column.kind == "date":
        whole = column.values.astype("datetime64[us]")
        exact = (whole.astype(column.values.dtype) == column.values) | (column.values != column.values)
        return [v if ok else "not a whole microsecond" for v, ok in zip(whole.tolist(), exact.tolist())]
    values = column.values.tolist()
    return [None if v is None or v != v else v for v in values] if column.kind != "text" else values


def _in_the_sheet(v) -> str:
    """The text of a cell of a workbook, worked out here once more."""
    if v is None or isinstance(v, str):
        return v or ""
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float)):
        text = f"{D(repr(v)):f}"
        return re.sub(r"\.0+$", "", text)
    if isinstance(v, dt.datetime):
        return v.isoformat()[:10] if v.time() == dt.time() else v.isoformat()
    return str(v) if isinstance(v, dt.timedelta) else v.isoformat()


def _records(data: bytes, p: dict):
    """(line, cells) of the file as it is, read a second time. One line after the other, so that a large file is not in memory twice."""
    if not p["delimiter"]:
        from python_calamine import CalamineWorkbook
        sheet = CalamineWorkbook.from_filelike(io.BytesIO(data)).get_sheet_by_name(p["sheet"])
        yield from ((i, [_in_the_sheet(v) for v in row]) for i, row in enumerate(sheet.to_python(skip_empty_area=False), 1))
        return
    before = 0
    reader = csv.reader(io.TextIOWrapper(io.BytesIO(data), "utf-8-sig" if p["encoding"] == "utf-8" else p["encoding"], newline=None), delimiter=p["delimiter"])
    for row in reader:
        yield before + 1, row
        before = reader.line_num


_SAYS_TOTAL = re.compile(r"(grand\s+)?sums?\s*:?|(.*\W)?(sub)?totals?\s*:?|(sub)?totals?\W.*|overall\s*:?", re.I)      # “East Total” and “Total for East” too


def _explained(reason: str, row: list, line: int, header: int, names: list) -> bool:
    """Whether a line that is not in the table looks like what it was called. A good row under a wrong name is lost data."""
    filled = [c.strip() for c in row if c.strip()]
    if reason == "above_names":
        return line < header
    if reason == "total_row":
        return any(_SAYS_TOTAL.fullmatch(c) for c in filled)
    if reason == "footer_note":
        return len(filled) <= 1
    if reason == "repeated_header":
        return [c.strip() for c in row[:len(names)]] == [c.strip() for c in names]
    return len(row) != len(names) if reason in ("extra_field", "possible_shift") else False


def _lines(data: bytes, table) -> list:
    """The raw lines read once more, and whether the text table holds each of them exactly."""
    p, out = table.layout.params, []
    named = {line: i for i, line in enumerate(table.lines.tolist())}
    aside, blank = {a[0]: a[1] for a in table.aside}, set(table.blank)
    if len(named) != len(table) or len(aside) != len(table.aside) or len(blank) != len(table.blank) or aside.keys() & blank or (aside.keys() | blank) & named.keys():
        out.append("A line of the file is counted twice.")
    width, seen, lost, wrong, moved, header = len(table.names), 0, False, False, False, p["header"]
    of_file, waits, there = [], [], set()
    excel = not p["delimiter"]
    for line, row in _records(data, p):
        i = named.get(line)
        if line == header:
            of_file = row
            while of_file and not of_file[-1].strip():
                of_file = of_file[:-1]
            moved = any(h.strip() and (j >= width or not table.names[j].startswith(h.strip())) for j, h in enumerate(row))
        if i is None:
            there.add(line)
            if line in blank:
                lost |= any(c.strip() for c in row)
            elif line in aside:
                waits.append((aside[line], row, line))
            else:
                lost |= any(c.strip() for c in row) and not (header and line <= header)
            continue
        seen += 1
        wrong |= any(c[i] != (x := row[j] if j < len(row) else "") and not (excel and not x and re.fullmatch(r"#[A-Z0-9/!?_]{2,18}", c[i])) for j, c in enumerate(table.cells)) or any(c.strip() for c in row[width:])
    lost |= any(not _explained(reason, row, line, header, of_file or table.names) for reason, row, line in waits)
    if lost or aside.keys() - there:
        out.append("A line of the file is neither in the table nor set aside for a reason that fits it.")
    if wrong or seen != len(named):
        out.append("A row of the table is not what the file has in that line.")
    if moved:
        out.append("A column does not have the name that the file gives it.")
    return out


def check(data: bytes, table, ops: Iterable[Op], result, promised: Optional[dict] = None) -> Verdict:
    """`promised`: {op id: Effect} as they were proposed or seen. Every one of them has to be there and equal."""
    try:
        problems = _check(data, table, in_order(ops), result, promised)
    except MemoryError:
        raise
    except Exception as e:  # noqa: BLE001 - whatever keeps it from checking, nothing is saved
        print(f"[cleaning] the check could not run: {type(e).__name__}", flush=True)
        return Verdict(COULD_NOT, [("", "The second computation could not run, so nothing was changed.")])
    return Verdict(DIFFERS if problems else VERIFIED, problems)


def _check(data: bytes, table, ops: list, result, promised: Optional[dict]) -> list:
    problems = [("", t) for t in _lines(data, table)]
    names = next((o.params["names"] for o in ops if o.name == "name_columns"), None) or table.names
    plain = lambda n: "".join(c for c in n.casefold() if c.isalnum())
    whose = {plain(n): j for j, n in enumerate(table.names)}
    if any(plain(n) != plain(table.names[j]) and whose.get(plain(n), j) != j for j, n in enumerate(names[:len(table.names)])):
        problems.append(("", "The names of two columns are exchanged."))
    s = _Again(names, table.cells)
    for op in ops:
        if op.name == "use_layout":
            s.effects[op.id] = Effect(aside=len(table.aside), cells=cells_digest([("", b"".join(a[0].to_bytes(8, "little", signed=True) for a in table.aside), b"")]))
        elif op.name == "name_columns":
            s.effects[op.id] = Effect(changed=sum(a != b for a, b in zip(names, table.names)))
        else:
            _again(s, op)
    for op in ops:
        if op.id not in result.effects or (odd := s.effects[op.id].differs(result.effects[op.id])):
            problems.append((op.id, f"“{sentence(op)}” did not do what the second computation gives ({', '.join(odd) if op.id in result.effects else 'it did not run'})."))
        if promised is not None and (op.id not in promised or s.effects[op.id].differs(promised[op.id])):
            problems.append((op.id, f"“{sentence(op)}” would do something else than what was shown."))
    if set(result.effects) - {o.id for o in ops}:
        problems.append(("", "Something was done that is not on the list."))
    if result.rows.tolist() != s.rows or Counter(result.aside) != Counter(s.aside):
        problems.append(("", "Rows are missing, or there are too many."))
    if sorted([*result.rows.tolist(), *(r for r, _ in result.aside)]) != list(range(len(table))):
        problems.append(("", "The rows that are kept and the rows that are set aside are not all rows of the file."))
    if dict(result.sides) != s.sides or sorted(result.marks) != sorted(s.marks):
        problems.append(("", "The texts beside a column, or the marks at rows, are not the ones that the list gives."))
    if list(result.columns) != list(s.columns):
        problems.append(("", "The columns are not the ones that the list gives."))
        return problems
    changed_by = defaultdict(list)
    for op in ops:
        for c in op.columns:
            changed_by[c].append(op.id)
    for name, column in result.columns.items():
        if column.kind != s.kinds[name] or _plain(column) != s.columns[name]:
            problems.append(((changed_by[name] or [""])[-1], f"`{name}` has a value that the second computation does not give."))
    return problems
