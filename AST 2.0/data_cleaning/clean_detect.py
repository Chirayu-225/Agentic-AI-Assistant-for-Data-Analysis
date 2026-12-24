"""
clean_detect.py - values that are read and still look wrong (section 10 of docs/design/cleaning-engine.md).

    candidates(names, columns, texts, day, taken) -> ([(Question, {choice: [operations]})], [(rule, column, count, sentence)])

Everything here is asked, never done alone. Nothing looks at the name of a column: with other names the same is found. Two detectors never ask about
one cell: the first one has it. `day`: when the file was uploaded, or None. `taken`: cells that are asked about already. All limits are start values, set on the dev split of the benchmark.
"""
from __future__ import annotations

import re
from collections import Counter
from itertools import combinations
from typing import NamedTuple

import numpy as np
import pandas as pd

from data_cleaning import clean_ops
from data_cleaning.clean_ops import ROW, Op

LEAST = 20                      # filled cells, before anything is said about a column
FEW = 0.05                      # of the cells: more than that is no mistake but how the data is
SAMPLE, MOST_NUMBERS, MOST_DATES, MOST_TEXTS = 5000, 12, 6, 12
AGREE = 0.95                    # of the rows, for a rule between columns. The rows that break it are the find
MOST_ROWS = 100_000             # in one question
FAR_YEARS = 10
_UNIT = re.compile(r"\s*([+-]?[0-9][0-9,.]*)\s*([A-Za-z]{1,3})\.?\s*")


class Asked(NamedTuple):
    rule: str
    column: str                 # "" for whole rows
    words: str
    choices: tuple              # of (key, words, [operations])
    rows: tuple
    detail: tuple


def candidates(names: list, columns: dict, texts: dict, day=None, taken=()) -> tuple:
    f = _Found(names, columns, texts, day, taken)
    if not any(len(c.values) for c in columns.values()):
        return f.asked, f.said                              # names and no rows
    for rule in (_scale_ends, _negative, _future, _end_first, _percent, _units, _zeros, _rules, _magnitude, _swapped, _near, _same_key, _same_name, _outliers):
        rule(f)
    return f.asked, f.said


class _Found:
    def __init__(self, names, columns, texts, day, taken=()):
        self.names, self.columns, self.texts, self.day = names, columns, texts, day
        self.asked, self.said, self.taken = [], [], set(taken)
        self.numbers = [n for n in names if columns[n].kind == "number"]
        self.dates = [n for n in names if columns[n].kind == "date"]
        self.words = [n for n in names if columns[n].kind == "text"]

    def filled(self, name) -> np.ndarray:
        c = self.columns[name]
        return c.values != "" if c.kind == "text" else ~pd.isna(c.values)

    def free(self, name: str, rows) -> tuple:
        rows = tuple(int(r) for r in rows if (name, int(r)) not in self.taken)[:MOST_ROWS]
        return rows

    def ask(self, rule, column, words, choices, rows, detail=None, cells=()) -> None:
        self.taken |= {(c, r) for c in (cells or (column,)) for r in rows}
        self.asked.append(Asked(rule, column, words, choices, tuple(rows), detail or ("rows", tuple(rows))))


def _at(rows) -> list:
    return [{"column": ROW, "op": "in", "value": list(rows)}]


def _blank(name, rows):
    return ("blank", "Leave them blank", [Op("blank_cells", (name,), {"where": _at(rows)})])


def _n(count: int, one: str, more: str = "") -> str:
    return f"{count:,} {one if count == 1 else more or one + 's'}"


# ── one column of numbers or dates ───────────────────────────────────────────

def _whole(v: np.ndarray) -> bool:
    return bool(len(v)) and bool((v == np.floor(v)).all())


def _scale_ends(f: _Found) -> None:
    """One to five, and a 7 or a 55 among them. Of a scale each step is used often; numbers of pieces get rare towards their end."""
    for name in f.numbers:
        v, there = f.columns[name].values, f.filled(name)
        n = int(there.sum())
        if n < LEAST or not _whole(v[there]):
            continue
        seen = Counter(v[there].tolist())
        bulk = sorted(x for x, k in seen.items() if k >= max(3, 0.02 * n))
        if not 4 <= len(bulk) <= 11 or bulk[-1] - bulk[0] != len(bulk) - 1 or bulk[0] not in (0, 1):
            continue
        strange = {x: k for x, k in seen.items() if x not in bulk}
        if not strange or sum(strange.values()) > FEW * n or min(seen[x] for x in bulk) < 10 * max(strange.values()):
            continue
        keeps = _keeps(f, name)                         # an order of 500 pieces is real when the amount agrees
        rows = f.free(name, [r for r in np.flatnonzero(there & ~np.isin(v, bulk)) if not any(ok[r] for ok in keeps)])
        if rows:
            f.ask("negative" if (v[list(rows)] < 0).all() else "off_scale", name, f"Nearly all values of `{name}` are on one short scale, and {_n(len(rows), 'value is', 'values are')} outside of it.", (_blank(name, rows),), rows)


def _negative(f: _Found) -> None:
    for name in f.numbers:
        v, there = f.columns[name].values, f.filled(name)
        below = there & (np.nan_to_num(v) < 0)
        if there.sum() < LEAST or not below.any() or below.sum() > FEW * there.sum():
            continue
        if not _whole(v[there]) or np.median(v[there]) > 1000:          # money: a refund or a correction is usual
            f.said.append(("below_zero", name, int(below.sum()), f"{_n(int(below.sum()), 'value')} of `{name}` {'is' if below.sum() == 1 else 'are'} below zero, as a refund is."))
            continue
        rows = f.free(name, np.flatnonzero(below))
        if rows:
            f.ask("negative", name, f"{_n(len(rows), 'value')} of `{name}` {'is' if len(rows) == 1 else 'are'} below zero and all others are not. It can be a mistake, or something that was given back.", (_blank(name, rows),), rows)


def _future(f: _Found) -> None:
    for name in f.dates:
        v, there = f.columns[name].values, f.filled(name)
        if there.sum() < LEAST:
            continue
        usual = np.sort(v[there])[int(0.95 * (there.sum() - 1))]
        limit = usual + np.timedelta64(FAR_YEARS * 365, "D")
        late = there & (v > limit)
        if f.day is not None:
            today = np.datetime64(pd.to_datetime(f.day, utc=True).tz_localize(None).normalize() + pd.Timedelta(days=2), "ns")
            if usual < today:
                after = there & (v >= today)
                days = np.unique(v[after].astype("datetime64[D]"))
                if not (len(days) >= 10 and len(days) >= 0.4 * ((days[-1] - days[0]).astype(int) + 1)):         # a calendar that goes on is a plan
                    late |= after
        if late.any() and late.sum() <= FEW * len(v) and late.sum() <= 0.2 * there.sum():
            rows = f.free(name, np.flatnonzero(late))
            f.ask("future_dates", name, f"{_n(len(rows), 'date')} in `{name}` {'lies' if len(rows) == 1 else 'lie'} after all others and in the future.", (_blank(name, rows),), rows)


def _end_first(f: _Found) -> None:
    """A date that is never before another one, and in a few rows it is."""
    for a, b in combinations(f.dates[:MOST_DATES], 2):
        x, y = f.columns[a].values, f.columns[b].values
        both = f.filled(a) & f.filled(b)
        n = int(both.sum())
        if n < LEAST:
            continue
        less, more = both & (x < y), both & (x > y)
        first, last, odd = (a, b, more) if less.sum() > more.sum() else (b, a, less)
        if not odd.any() or odd.sum() > FEW * len(both) or odd.sum() > 0.2 * n or max(less.sum(), more.sum()) < 0.5 * n:
            continue
        rows = [r for r in f.free(last, np.flatnonzero(odd)) if (first, r) not in f.taken]
        if rows:
            f.ask("end_before_start", last, f"`{last}` is before `{first}` in {_n(len(rows), 'row')}, and not in the others. One of the two dates is wrong.",
                  (_blank(last, rows), ("aside", "Set these rows aside", [Op("set_aside_rows", (), {"where": _at(rows), "reason": "impossible_value"})])), rows)


def _percent(f: _Found) -> None:
    for name in f.numbers:
        v, there = f.columns[name].values, f.filled(name)
        got = v[there]
        if len(got) < LEAST or (got < 0).any():
            continue
        small, large = got[(got > 0) & (got <= 1)], got[got > 1]
        if len(small) >= 0.75 * len(got) and 0 < len(large) <= 0.2 * len(got) and large.max() <= 100 and len(np.unique(small)) >= 3 and large.min() > 1.5 and not _whole(small):
            fits = (large / 100 >= small.min() * 0.5) & (large / 100 <= max(small.max() * 1.5, 0.01))
            where, factor, what = "> 1", "0.01", "percentages such as 15 among fractions such as 0.15"
            hit, limit = there & (np.nan_to_num(v) > 1), {"column": name, "op": ">", "value": 1}
        elif len(large) >= 0.6 * len(got) and 0 < len(got[(got > 0) & (got < 1)]) <= 0.2 * len(got) and large.max() <= 100 and _whole(large):
            fits = np.isin(np.round(got[(got > 0) & (got < 1)] * 100, 6), large)
            where, factor, what = "< 1", "100", "fractions such as 0.15 among percentages such as 15"
            hit, limit = there & (np.nan_to_num(v) > 0) & (np.nan_to_num(v) < 1), {"column": name, "op": "<", "value": 1}
        else:
            continue
        rows = f.free(name, np.flatnonzero(hit))
        if fits.mean() >= 0.9 and rows and len(rows) == hit.sum():
            f.ask("percent_scale", name, f"`{name}` seems to hold {what}: {_n(len(rows), 'value')}. More than 100% can also be real.",
                  (("scale", "Write them like the others", [Op("scale", (name,), {"factor": factor, "where": [limit]})]),), rows, ("percent_scale", where))


def _outliers(f: _Found) -> None:
    """Only said: a large order is a large order."""
    for name in f.numbers:
        v, there = f.columns[name].values, f.filled(name)
        got = v[there]
        if len(got) < 100:
            continue
        x = np.log10(got) if (got > 0).all() else got
        middle = np.median(x)
        spread = 1.4826 * np.median(np.abs(x - middle))
        if spread <= 0:
            continue
        far = np.zeros(len(v), dtype=bool)
        far[there] = np.abs(x - middle) > 8 * spread
        rows = f.free(name, np.flatnonzero(far))
        if rows and len(rows) <= 0.01 * len(got) + 1:
            f.said.append(("outlier", name, len(rows), f"{_n(len(rows), 'value')} of `{name}` {'is' if len(rows) == 1 else 'are'} far from the others. Nothing was changed."))


# ── one column of text ───────────────────────────────────────────────────────

def _units(f: _Found) -> None:
    for name in f.words:
        there = f.filled(name)
        texts = Counter(f.texts[name][there].tolist())
        total = sum(texts.values())
        if total < LEAST:
            continue
        cells = {t: m for t in texts if (m := _UNIT.fullmatch(t))}
        n = sum(texts[t] for t in cells)
        if n < 0.8 * total or any(ch.isdigit() for t in texts if t not in cells for ch in t):         # words such as N/A are asked about on their own
            continue
        units = Counter()
        for t, m in cells.items():
            units[m[2]] += texts[t]
        plain = {u: u if clean_ops.family(u) else u.lower() if len(u) > 1 and not u.isupper() or u in ("KG", "CM", "KM", "ML", "KB", "MB", "GB", "TB") else u for u in units}      # M and MM are millions
        kinds = {clean_ops.family(p) for p in plain.values()}
        if len(kinds) != 1 or None in kinds:
            continue
        sizes = Counter()
        for u, k in units.items():
            sizes[plain[u]] += k
        if len(sizes) < 2 and next(iter(sizes)) in ("m", "g", "t", "s", "h", "l", "in"):         # one letter alone can be anything
            continue
        most = [u for u, _ in sorted(sizes.items(), key=lambda x: (-x[1], x[0]))]
        choices = tuple((u, f"Write all in {u}", [Op("convert_unit", (name,), {"to": u, "units": sorted(sizes)})]) for u in most[:3])
        less = {t for t, m in cells.items() if plain[m[2]] != most[0]}              # with one unit no cell is odd: the question is about the column
        rows = f.free(name, np.flatnonzero(pd.Series(f.texts[name]).isin(less).to_numpy()))
        f.ask("units", name, f"`{name}` holds numbers with a unit ({', '.join(most[:4])}). As text it cannot be added up." if len(most) == 1 else f"`{name}` holds {len(most)} units ({', '.join(most[:4])}), so its numbers cannot be compared.",
              choices, rows, ("units", tuple(sorted(sizes))))


def _zeros(f: _Found) -> None:
    for name in f.words:
        values = f.columns[name].values
        seen = Counter(t for t in values.tolist() if t)
        total = sum(seen.values())
        shape = Counter()
        for t, n in seen.items():
            m = re.fullmatch(r"([A-Za-z]*[-_/]?)([0-9]+)", t)
            shape[(m[1], len(m[2])) if m else None] += n
        if total < LEAST or shape[None] > 0.02 * total or None in shape and shape[None]:
            continue
        heads = {h for h, _ in shape}
        if heads != {""}:                               # pad_left knows only digits
            continue
        (_, width), n = max(shape.items(), key=lambda x: (x[1], x[0][1]))
        short = {t for t in seen if len(t) < width}
        zeros = sum(k for t, k in seen.items() if len(t) == width and t[0] == "0")
        if not short or any(w > width for _, w in shape) or n < 0.8 * total or not zeros or width < 3:
            continue
        rows = f.free(name, np.flatnonzero(pd.Series(values).isin(short).to_numpy()))
        f.ask("lost_zeros", name, f"The codes in `{name}` have {width} digits, some with zeros in front, and {_n(len(rows), 'one is', 'are')} shorter.",
              (("pad", f"Put zeros in front, up to {width} digits", [Op("pad_left", (name,), {"width": width})]),), rows, ("zeros", width))


# ── rules between columns ────────────────────────────────────────────────────

def _places(v: np.ndarray) -> int:
    some = v[~np.isnan(v)][:500]
    return next((k for k in range(5) if np.allclose(some, np.round(some, k), rtol=0, atol=1e-9)), 5)


def _holds(kind: str, a, b, c, places: int) -> np.ndarray:
    want = a * b if kind == "product" else a + b
    return np.abs(want - c) <= 0.5 * 10.0 ** -places + 1e-9 * np.maximum(np.abs(want), 1) + (1e-9 if places else 0)


def _found_rules(f: _Found) -> list:
    """[(kind, a, b, c, the rows that keep it, the rows that can be tested)], the best one for each c."""
    if hasattr(f, "found_rules"):
        return f.found_rules
    names = [n for n in f.numbers if f.filled(n).sum() >= 100 and len(np.unique(f.columns[n].values[f.filled(n)][:SAMPLE])) >= 3][:MOST_NUMBERS]
    v = {n: f.columns[n].values for n in names}
    size = len(next(iter(v.values()))) if v else 0
    pick = np.linspace(0, size - 1, min(size, SAMPLE)).astype(int) if size else np.zeros(0, dtype=int)
    places, best = {n: _places(v[n]) for n in names}, {}
    for a, b in combinations(names, 2):
        for c in names:
            if c in (a, b) or len(np.unique(v[c][pick])) < 10:
                continue
            for kind in ("product", "sum"):
                for at in (pick, slice(None)):          # on a part first, then on all
                    x, y, z = v[a][at], v[b][at], v[c][at]
                    whole = ~(np.isnan(x) | np.isnan(y) | np.isnan(z))
                    n = whole.sum()
                    ok = whole & _holds(kind, x, y, z, places[c]) if n >= min(100, len(x)) and n else whole & False
                    trivial = (np.isclose(x, 1) | np.isclose(y, 1)) if kind == "product" else (x == 0) | (y == 0)
                    if ok.sum() < AGREE * n or not n or (whole & ~trivial & (z != 0)).sum() < 0.5 * n:
                        break
                else:
                    if n >= 100 and (c not in best or ok.sum() > best[c][4].sum()):
                        best[c] = (kind, a, b, c, ok, whole)
    f.found_rules = list(best.values())
    return f.found_rules


def _keeps(f: _Found, name: str) -> list:
    return [ok for kind, a, b, c, ok, _ in _found_rules(f) if name in (a, b, c)]


def _usual(v: np.ndarray) -> tuple:
    low, high = np.nanquantile(v, [0.25, 0.75])
    return low - 1.5 * (high - low), high + 1.5 * (high - low), high + 10 * (high - low), high - low


def _rules(f: _Found) -> None:
    for kind, a, b, c, ok, whole in _found_rules(f):
        sign = "×" if kind == "product" else "+"
        said = f"`{c}` is `{a}` {sign} `{b}`"
        odd = whole & ~ok
        x, y, z = (f.columns[n].values for n in (a, b, c))
        shifted = {}
        if kind == "product" and odd.any():
            with np.errstate(divide="ignore", invalid="ignore"):
                times = z / (x * y)
            for factor, by in (("0.01", 100.0), ("0.001", 1000.0), ("100", 0.01), ("1000", 0.001)):
                for r in np.flatnonzero(odd & (np.abs(times / by - 1) < 0.02)):           # c is too large, or a or b too small
                    shifted[int(r)] = _which(f, ((c, z, factor), (a, x, {"0.01": "100", "0.001": "1000", "100": "0.01", "1000": "0.001"}[factor]), (b, y, {"0.01": "100", "0.001": "1000", "100": "0.01", "1000": "0.001"}[factor])), int(r))
        groups: dict = {}
        for r, (name, factor) in shifted.items():
            groups.setdefault((name, factor), []).append(r)
        for (name, factor), rows in sorted(groups.items()):
            rows = f.free(name, sorted(rows))
            if rows:
                large = factor.startswith("0")
                times = {"0.01": "100", "0.001": "1,000"}.get(factor) or f"{int(factor):,}"
                f.ask("magnitude", name, f"{said} everywhere else. In {_n(len(rows), 'row')} `{name}` is {times} times too {'large' if large else 'small'} for that.",
                      (("scale", f"{'Divide' if large else 'Multiply'} by {times}", [Op("scale", (name,), {"factor": factor, "where": _at(rows)})]), _blank(name, rows)), rows)
        rest = [r for r in np.flatnonzero(odd).tolist() if r not in shifted and not any((n, r) in f.taken for n in (a, b, c))]
        if rest:
            f.ask("broken_rule", c, f"{said} everywhere else. In {_n(len(rest), 'row')} it is not, so one of the three is wrong.",
                  (_blank(c, rest[:MOST_ROWS]),), tuple(rest[:MOST_ROWS]))
        empty = ~f.filled(c) & f.filled(a) & f.filled(b)
        if empty.any() and empty.sum() <= 0.5 * len(empty):
            rows = tuple(np.flatnonzero(empty).tolist())
            f.asked.append(Asked("fill_by_rule", c, f"{said}, except in {_n(int(odd.sum()), 'row')}. {_n(len(rows), 'blank')} of `{c}` can be worked out from it.",
                                 (("fill", "Work them out", [Op("fill", (c,), {"rule": {"kind": kind, "from": [a, b]}})]),), rows[:MOST_ROWS], ("fill", kind, a, b)))


def _which(f: _Found, parts: tuple, r: int) -> tuple:
    """Of the three columns of a rule, the one whose value is unusual and becomes usual."""
    best = []
    for name, v, factor in parts:
        low, high, _, reach = _usual(v)
        now, then = v[r], v[r] * float(factor)
        out = max(low - now, now - high, 0) / (reach or 1)
        best.append((not (low <= then <= high), -out, name, factor))
    return min(best)[2:]


def _magnitude(f: _Found) -> None:
    """Without a rule there is only the size. It is said that the order may be real."""
    for name in f.numbers:
        v, there = f.columns[name].values, f.filled(name)
        got = v[there]
        if len(got) < 100 or (got <= 0).any():
            continue
        low, high, far, reach = _usual(got)
        if reach <= 0 or low < -4 * reach:
            continue
        keeps = _keeps(f, name)
        odd = [r for r in np.flatnonzero(there & (np.nan_to_num(v) > far)).tolist() if not any(ok[r] for ok in keeps)]
        if not odd or len(odd) > 0.02 * len(got) + 1:
            continue
        cents = _places(np.delete(v, odd)) > 0
        if not cents and np.median(got) < 100:          # 300 pieces among orders of 3: that is what a large order looks like
            continue
        for factor, by in (("0.01", 100), ("0.001", 1000)):
            rows = f.free(name, [r for r in odd if max(low, got.min() * 0.9) <= v[r] / by <= high and (not cents or v[r] == np.floor(v[r]))])
            if rows and len(odd) == len([r for r in odd if low <= v[r] / 100 <= high or low <= v[r] / 1000 <= high]):         # a long tail has sizes in between
                f.ask("magnitude", name, f"{_n(len(rows), 'value')} of `{name}` would be usual if divided by {by:,}. It may also be a real large one.",
                      (("scale", f"Divide by {by:,}", [Op("scale", (name,), {"factor": factor, "where": _at(rows)})]), _blank(name, rows)), rows)


# ── rows ─────────────────────────────────────────────────────────────────────

def _codes(f: _Found, name: str) -> np.ndarray:
    return pd.factorize(f.columns[name].values)[0]


def _swapped(f: _Found) -> None:
    usual = {}
    for name in f.words[:MOST_TEXTS]:
        seen = Counter(t for t in f.columns[name].values.tolist() if t)
        total = sum(seen.values())
        strong = {t for t, n in seen.items() if n >= max(3, 0.01 * total)}
        if total >= LEAST and 2 <= len(strong) <= 60 and sum(seen[t] for t in strong) >= 0.9 * total:
            usual[name] = strong
    for b, of_b in usual.items():
        for a in f.words[:MOST_TEXTS]:
            if a == b or a in usual and a < b:
                continue
            x, y = f.columns[a].values, f.columns[b].values
            if a in usual and usual[a] & of_b:
                continue
            odd = pd.Series(x).isin(of_b).to_numpy() & ~pd.Series(y).isin(of_b).to_numpy() & (y != "")
            if not odd.any() or odd.sum() > FEW * len(odd) or pd.Series(x).isin(of_b).sum() > FEW * len(odd) or any(any(c.isdigit() for c in t) for t in y[odd]):
                continue
            rows = f.free(a, np.flatnonzero(odd))
            if rows:
                f.ask("swapped", "", f"In {_n(len(rows), 'row')} `{a}` holds a value of `{b}`, and the other way round.", (("swap", "Exchange them", [Op("swap_columns", (a, b), {"where": _at(rows)})]),), rows, cells=(a, b))


def _keys(f: _Found) -> list:
    """Columns that name a row: nearly all different, of one shape, or whole numbers in a row. Not an amount that is rarely the same."""
    out = []
    for name in f.names:
        c, there = f.columns[name], f.filled(name)
        n = int(there.sum())
        if n < LEAST or n < 0.98 * len(there) or c.kind not in ("text", "number"):
            continue
        got = c.values[there]
        if len(pd.unique(got)) < 0.95 * n:
            continue
        if c.kind == "number":
            if _whole(got) and got.max() - got.min() < 3 * n:
                out.append(name)
        elif any(re.fullmatch(r"[0-9]+([-/.: ][0-9]+)+", t) for t in got[:50].tolist()):                  # a day or a time, not a name of a row
            continue
        elif len({re.sub(r"[0-9]+", "9", t) for t in got[:2000].tolist()}) <= 3 and all(any(ch.isdigit() for ch in t) for t in got[:200].tolist()):
            out.append(name)
    return out


def _near(f: _Found) -> None:
    keys = _keys(f)
    others = [n for n in f.names if n not in keys]
    if len(others) < 4 or len(next(iter(f.columns.values())).values) > 500_000:
        return
    codes = {n: _codes(f, n).astype(np.int64) for n in others}
    odds = np.random.default_rng(7).integers(1, 2 ** 62, size=len(others), dtype=np.int64)
    total = np.zeros(len(next(iter(codes.values()))), dtype=np.int64)
    with np.errstate(over="ignore"):
        parts = {n: (codes[n] + 2) * k * (codes[n] * 2654435761 + 97) for n, k in zip(others, odds)}
        for p in parts.values():
            total = total + p
    rare = sum(codes[n].max() + 1 >= 10 for n in others)
    copies, column_of = {}, {}
    for t in [n for n in others if f.columns[n].kind == "text"][:MOST_TEXTS]:
        if rare - (codes[t].max() + 1 >= 10) < 2:         # rows that share only common values are not one record
            continue
        with np.errstate(over="ignore"):
            rest = pd.Series(total - parts[t])
        again = np.flatnonzero(rest.duplicated(keep=False).to_numpy())
        if not len(again) or len(again) > 0.2 * len(rest):
            continue
        for _, rows in pd.Series(again).groupby(rest.to_numpy()[again]):
            rows = rows.tolist()
            if len(rows) > 3:
                continue
            for i, j in combinations(rows, 2):
                x, y = f.columns[t].values[i], f.columns[t].values[j]
                if x != y and near(x, y) and all(codes[n][i] == codes[n][j] for n in others if n != t):
                    copies[j], column_of[j] = i, t
    if copies:
        rows = tuple(sorted(copies))[:MOST_ROWS]
        f.taken |= {("", r) for r in rows}
        f.asked.append(Asked("near_copies", "", f"{_n(len(rows), 'row is', 'rows are')} the same as another one except for a letter or two in {' and '.join(f'`{c}`' for c in sorted(set(column_of.values()))[:3])}. It can be one record twice, or two people.",
                             (("aside", "Set the later ones aside", [Op("set_aside_rows", (), {"where": _at(rows), "reason": "copy"})]),), rows, ("rows", rows)))


def near(a: str, b: str) -> bool:
    """One or two letters lost, added, changed or exchanged. Digits have to be the same: they are numbers of something."""
    a, b = a.casefold(), b.casefold()
    if min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 2 or [c for c in a if c.isdigit()] != [c for c in b if c.isdigit()]:
        return False
    most = 2 if min(len(a), len(b)) >= 8 else 1
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1] <= most


def _same_key(f: _Found) -> None:
    """One order twice with another amount. A place on a shelf that holds two things is no key: such rows have little in common."""
    keys = _keys(f)
    for name in keys:
        c, there = f.columns[name], f.filled(name)
        again = np.flatnonzero(pd.Series(c.values).duplicated(keep=False).to_numpy() & there)
        others = [n for n in f.names if n != name]
        if not len(again) or len(again) > 2 * FEW * there.sum() or len(others) < 2:
            continue
        frame = np.column_stack([_codes(f, n)[again] for n in others])
        own = np.array([n in keys for n in others])
        first, last, differ = [], [], Counter()
        for _, g in pd.Series(np.arange(len(again))).groupby(pd.Series(c.values[again])):
            g = g.tolist()
            for k in g[1:]:
                other = frame[g[0]] != frame[k]
                if 0 < other.sum() <= 0.5 * len(others) and not other[own].any() and ("", int(again[k])) not in f.taken:          # an exact copy is another question
                    first.append(int(again[g[0]]))
                    last.append(int(again[k]))
                    differ.update(others[i] for i in np.flatnonzero(other))
        if not last or len(last) < 0.5 * (len(again) - len(set(c.values[again].tolist()))):
            continue
        last, first, which = tuple(sorted(set(last)))[:MOST_ROWS], tuple(sorted(set(first)))[:MOST_ROWS], [n for n, _ in differ.most_common(3)]
        f.asked.append(Asked("same_key", "", f"`{name}` names each row once, except in {_n(len(last), 'row')}. There {', '.join(f'`{d}`' for d in which)} {'differs' if len(which) == 1 else 'differ'}.",
                             (("first", "Keep the first", [Op("set_aside_rows", (), {"where": _at(last), "reason": "copy"})]), ("last", "Keep the last", [Op("set_aside_rows", (), {"where": _at(first), "reason": "copy"})])), last, ("rows", last)))


def _same_name(f: _Found) -> None:
    """A code that always has the same name, and in a few rows another one."""
    few = {n: _codes(f, n) for n in f.words[:MOST_TEXTS]}
    few = {n: c for n, c in few.items() if 5 <= c.max() + 1 <= 0.2 * max(len(c), 1)}
    for a, b in combinations(few, 2):
        for x, y in ((a, b), (b, a)):
            if not all(any(ch.isdigit() for ch in t) for t in list(pd.unique(f.columns[x].values))[:20] if t):       # x is the code
                continue
            both = f.filled(x) & f.filled(y)
            t = pd.DataFrame({"x": few[x][both], "y": few[y][both]})
            if len(t) < 100:
                continue
            usual = t.groupby("x")["y"].agg(lambda g: g.value_counts().idxmax())
            odd = (t["y"] != t["x"].map(usual)).to_numpy()
            if not odd.any() or odd.mean() > 0.02 or len(set(usual)) < 0.9 * len(usual):
                continue
            rows = f.free(y, np.flatnonzero(both)[odd])
            if rows:
                f.ask("same_name", y, f"Each `{x}` has one `{y}`, except in {_n(len(rows), 'row')}.", (_blank(y, rows),), rows)
