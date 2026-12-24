"""
clean_look.py - defects that clean_bench.py does not have, each beside correct data that only looks like it (section 16 of docs/design/cleaning-engine.md).

    python -m evaluation.clean_look [--adapter app|engine]        the dev split; clean_score --frozen has the other one

A case is a small file with the truth of every cell. It is either a defect or a look-alike:
    defect       right      every cell that has the defect ends as the truth
                 asked      ... or is left, and a point is open for its column or for whole rows
                 silent     it is left (or blank), and nothing says so
                 wrong      a cell has another value than before, and not the true one
    look-alike   untouched  every cell keeps its value, and there is no question about it
                 asked      a false question
                 changed    damage

A case is a pure function of (kind, split, seed), and the two splits differ in names, sizes, places and values. This file imports nothing of the
cleaner, except in the two adapters at the end.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
import random
import sys
import zipfile
from typing import NamedTuple

from evaluation.clean_score import wilson

MANIFEST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "eval_data", "clean_bench", "MANIFEST_LOOK.json")
SEEDS = 11                      # 18 look-alikes that may not be asked about, 11 times: 0 false questions then means at most 1.9% with 95% certainty
MAY_ASK = {"decimal_comma", "called_total"}      # "1,2" can be a list or a decimal, and a row called Total can be a sum that is wrong: the design wants the question
SPLIT = {"dev": {"rows": 130, "amount": "amount", "date": "sold", "who": "customer", "code": "ref", "city": "city"},
         "frozen": {"rows": 170, "amount": "net_value", "date": "booked_on", "who": "client", "code": "part", "city": "town"}}
NAMES = {"dev": ["Rohan Mehta", "Asha Rao", "Ben Carter", "Lena Vogt", "Mira Shah", "Tom Reed", "Ivy Chen", "Omar Aziz"],
         "frozen": ["Kiran Bedi", "Nora Quinn", "Paul Weber", "Sara Holm", "Dev Anand", "Lucy Park", "Igor Petrov", "Maya Lind"]}
CITIES = {"dev": ["Pune", "Delhi", "Chennai", "Mumbai", "Jaipur"], "frozen": ["Lyon", "Porto", "Turin", "Ghent", "Malmo"]}


class Case(NamedTuple):
    name: str
    kind: str                   # "defect" | "look_alike"
    file: str
    data: bytes
    truth: dict                 # {column: [canonical value of every raw row, "" for blank]}
    at: list                    # [(row, column)] of the defect, or of what looks like one. column None: the whole row
    gone: list                  # raw rows that are not data


def _csv(columns: dict, sep=",") -> bytes:
    quote = lambda v: '"' + v.replace('"', '""') + '"' if any(c in v for c in ',";\n') else v
    n = len(next(iter(columns.values())))
    return "\n".join([sep.join(map(quote, columns)), *(sep.join(quote(str(columns[c][i])) for c in columns) for i in range(n))]).encode() + b"\n"


class Base:
    """An ordinary table: key, date, person, place, quantity, price and amount = quantity x price."""

    def __init__(self, split: str, name: str, seed: int):
        self.r, self.w, self.split = random.Random(f"look/{split}/{name}/{seed}"), SPLIT[split], split
        self.n = n = self.w["rows"] + self.r.randint(0, 20)
        w, r = self.w, self.r
        start = dt.date(2025, 1, 20) if split == "dev" else dt.date(2024, 5, 21)
        days = [start + dt.timedelta(days=int(i * 200 / n)) for i in range(n)]
        qty, price = [r.randint(1, 9) for _ in range(n)], [r.randint(80, 400) + r.choice([0, 25, 50, 75]) / 100 for _ in range(n)]
        self.truth = {"key": [f"K{i + 1:04d}" for i in range(n)], w["date"]: [d.isoformat() for d in days], w["who"]: [r.choice(NAMES[split]) for _ in range(n)],
                      w["city"]: [r.choice(CITIES[split]) for _ in range(n)], "qty": [str(q) for q in qty], "price": [f"{p:.2f}" for p in price], w["amount"]: [f"{q * p:.2f}" for q, p in zip(qty, price)]}
        self.shown = {c: list(v) for c, v in self.truth.items()}
        self.at, self.gone = [], []

    def some(self, k: int) -> list:
        return sorted(self.r.sample(range(3, self.n - 3), k))

    def column(self, name: str, truth: list, shown: list, at=None) -> None:
        self.truth[name], self.shown[name] = list(truth), list(shown)
        self.at += [(i, name) for i in (range(len(shown)) if at is None else at)]

    def row(self, at: int, values: dict, data=True) -> None:
        """One more row, in front of row `at`."""
        for c in self.truth:
            self.shown[c].insert(at, values.get(c, ""))
            self.truth[c].insert(at, values.get(c, ""))
        self.n += 1
        if not data:
            self.gone.append(at)


def _decimal(x: float) -> str:
    whole, part = f"{x:.2f}".split(".")
    return whole + "," + part


def _lakh(n: int) -> str:
    s = str(n)
    head, tail, parts = s[:-3], s[-3:], []
    while head:
        parts.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([*parts, tail])


# ── each maker changes a Base. The name is "defect" and "look-alike" of the same thing ───────────

def decimal_comma(b, bad):
    values = [b.r.randint(100, 99999) / 100 for _ in range(b.n)]
    if bad:
        b.column("fee", [f"{v:.2f}" for v in values], [_decimal(v) for v in values])
    else:                                       # two answers of a form in one cell
        lists = [f"{b.r.randint(1, 9)},{b.r.randint(1, 9)}" for _ in range(b.n)]
        b.column("choices", lists, lists)


def lakh_words(b, bad):
    if bad:
        v = [b.r.randint(2, 90) for _ in range(b.n)]
        b.column("budget", [str(x * 10000) for x in v], [f"{x / 10:g} lakh" if i % 2 else f"{x / 1000:g} crore" for i, x in enumerate(v)])
    else:
        v = [b.r.randint(100000, 9900000) for _ in range(b.n)]
        b.column("budget", [str(x) for x in v], [_lakh(x) for x in v])


def currencies(b, bad):
    v = [b.r.randint(10, 900) for _ in range(b.n)]
    marks = ["AUD ", "CAD "] if b.split == "dev" else ["€", "£"]
    b.column("fee", [f"{(marks[i % 2] if bad else marks[0])}{x}" for i, x in enumerate(v)] if bad else [str(x) for x in v], [f"{marks[i % 2 if bad else 0]}{x}" for i, x in enumerate(v)])


def short_years(b, bad):
    old = [dt.date(b.r.randint(1940, 1999) if bad else b.r.randint(2021, 2025), b.r.randint(1, 12), b.r.randint(13, 28)) for _ in range(b.n)]
    b.column("born" if bad else "joined", [d.isoformat() for d in old], [d.strftime("%d/%m/%y") for d in old])


def time_of_day(b, bad):
    v = [dt.datetime(2025, b.r.randint(1, 9), b.r.randint(13, 28), b.r.randint(1, 23), b.r.randint(0, 59)) for _ in range(b.n)]
    b.column("opened", [x.isoformat(sep=" ") for x in v], [x.strftime("%d/%m/%Y %H:%M") for x in v] if bad else [x.strftime("%Y-%m-%d %H:%M") for x in v])


def plain_codes(b, bad):
    if bad:                                     # nothing in the name says that it is a code
        v = [f"{b.r.randint(1, 99999):05d}" for _ in range(b.n)]
        v[3] = "00042"
        b.column(b.w["code"], v, v)
    else:
        v = [str(b.r.randint(1, 99999)) for _ in range(b.n)]
        b.column("visits", v, v)


def called_total(b, bad):
    if bad:                                     # a real total row
        sums = {c: f"{sum(float(x) for x in b.truth[c]):.2f}" for c in ("price", b.w["amount"])}
        b.row(b.n, {b.w["who"]: "", "key": "Total", **sums, "qty": str(sum(map(int, b.truth["qty"])))}, data=False)
        b.at = [(b.n - 1, None)]
    else:                                       # the oil company
        at = b.r.randint(20, b.n - 10)
        for c in (b.truth, b.shown):
            c["key"][at] = "Total"
        b.at = [(at, None)]


def two_sheets(b, bad):
    b.at = [(0, None)]


def same_names(b, bad):
    if bad:                                     # "Amount" and "amount" are two columns
        v = [str(b.r.randint(1, 500)) for _ in range(b.n)]
        b.column(b.w["amount"].upper(), v, v)
    else:
        b.column(b.w["amount"] + "_2", [str(b.r.randint(1, 500)) for _ in range(b.n)], [])
        b.shown[b.w["amount"] + "_2"] = list(b.truth[b.w["amount"] + "_2"])
        b.at = [(i, b.w["amount"] + "_2") for i in range(b.n)]


def hundred_times(b, bad):
    for i in b.some(2):
        c = b.w["amount"]
        if bad:
            b.shown[c][i] = f"{float(b.truth[c][i]) * 100:.2f}"
        else:                                   # a real order that is 100 times larger
            q = int(b.truth["qty"][i]) * 100
            b.truth["qty"][i] = b.shown["qty"][i] = str(q)
            b.truth[c][i] = b.shown[c][i] = f"{q * float(b.truth['price'][i]):.2f}"
        b.at.append((i, c))


def units(b, bad):
    v = [b.r.randint(200, 9000) / 100 for _ in range(b.n)]
    odd = set(b.some(6))
    if bad:
        b.column("weight", [f"{x:.2f}" for x in v], [f"{x * 1000:.0f} g" if i in odd else f"{x:.2f} kg" for i, x in enumerate(v)], sorted(odd))
    else:                                       # M is a million here, and MM is not a millimetre
        s = [f"{b.r.randint(1, 90)} {'MM' if i in odd else 'M'}" for i in range(b.n)]
        b.column("deal_size", s, s, sorted(odd))


def percent(b, bad):
    odd = set(b.some(5))
    if bad:
        v = [b.r.randint(5, 40) for _ in range(b.n)]
        b.column("discount", [f"{x / 100:.2f}" for x in v], [str(x) if i in odd else f"{x / 100:.2f}" for i, x in enumerate(v)], sorted(odd))
    else:                                       # growth of 180% is real
        v = [f"{(b.r.randint(110, 240) if i in odd else b.r.randint(-20, 90)) / 100:.2f}" for i in range(b.n)]
        b.column("growth", v, v, sorted(odd))


def negative(b, bad):
    odd = set(b.some(2 if bad else b.n // 8))
    v = [b.r.randint(1, 5) if bad else b.r.randint(1, 90) for _ in range(b.n)]
    if bad:
        b.column("rating", ["" if i in odd else str(x) for i, x in enumerate(v)], [str(-x) if i in odd else str(x) for i, x in enumerate(v)], sorted(odd))
    else:
        s = [str(-x) if i in odd else str(x) for i, x in enumerate(v)]
        b.column("stock_change", s, s, sorted(odd))


def future(b, bad):
    odd = set(b.some(1 if bad else b.n // 3))
    late = lambda i: (dt.date(2061 + b.r.randint(0, 9), 3, 14) if bad else dt.date(2027, b.r.randint(1, 12), b.r.randint(1, 28))).isoformat()
    base = b.truth[b.w["date"]]
    shown = [late(i) if i in odd else base[i] for i in range(b.n)]
    b.column("delivered" if bad else "appointment", ["" if i in odd else x for i, x in enumerate(shown)] if bad else shown, shown, sorted(odd))


def end_first(b, bad):
    odd = set(b.some(2))
    start = [dt.date.fromisoformat(x) for x in b.truth[b.w["date"]]]
    end = [d + dt.timedelta(days=b.r.randint(1, 30)) for d in start]
    shown = [(start[i] - dt.timedelta(days=12) if bad else start[i]) if i in odd else end[i] for i in range(b.n)]      # the same day is no mistake
    b.column("closed", ["" if bad and i in odd else x.isoformat() for i, x in enumerate(shown)], [x.isoformat() for x in shown], sorted(odd))


def swapped(b, bad):
    who, city = b.w["who"], b.w["city"]
    for i in b.some(2):
        if bad:
            b.shown[who][i], b.shown[city][i] = b.shown[city][i], b.shown[who][i]
        else:                                   # a person with the name of a place
            b.truth[who][i] = b.shown[who][i] = "Austin" if b.split == "dev" else "Florence"
        b.at += [(i, who)]


def near_rows(b, bad):
    i = b.some(1)[0]
    row = {c: b.truth[c][i] for c in b.truth}
    if bad:                                     # one record twice, with one letter lost
        row["key"], row[b.w["who"]] = f"K{b.n + 1:04d}", row[b.w["who"]][:-1]
    else:                                       # two people with similar names
        first, last = row[b.w["who"]].split()
        row["key"], row[b.w["who"]], row["qty"] = f"K{b.n + 1:04d}", f"{first} {last[:-1]}{'k' if last[-1] != 'k' else 'n'}", str(int(row["qty"]) + 1)
        row[b.w["amount"]] = f"{int(row['qty']) * float(row['price']):.2f}"
    b.row(b.n, row, data=not bad)
    b.at = [(b.n - 1, None)]


def spelling(b, bad):
    places = CITIES[b.split]
    odd = set(b.some(5))
    if bad:
        v = [b.r.choice(places) for _ in range(b.n)]
        b.column("branch", v, [x.upper() if i in odd else x for i, x in enumerate(v)], sorted(odd))
    else:
        grades = [b.r.choice(["A+", "A-", "C", "C++", "C#"]) for _ in range(b.n)]
        b.column("grade", grades, grades)


def lost_zeros(b, bad):
    odd = set(b.some(5))
    if bad:
        v = [f"{b.r.randint(1, 99999):05d}" for _ in range(b.n)]
        for i in odd:
            v[i] = "00" + v[i][2:]
        b.column("post", v, [x.lstrip("0") if i in odd else x for i, x in enumerate(v)], sorted(odd))
    else:                                       # room numbers of one to four digits
        v = [str(b.r.randint(1, 1200)) for _ in range(b.n)]
        b.column("room", v, v)


def missing_number(b, bad):
    odd = set(b.some(4 if bad else 1))
    v = [b.r.randint(1000, 90000) if not bad else b.r.randint(20, 60) for _ in range(b.n)]
    if bad:
        b.column("age", ["" if i in odd else str(x) for i, x in enumerate(v)], ["999" if i in odd else str(x) for i, x in enumerate(v)], sorted(odd))
    else:
        s = ["99999" if i in odd else str(x) for i, x in enumerate(v)]
        b.column("income", s, s, sorted(odd))


KINDS = {f.__name__: f for f in (decimal_comma, lakh_words, currencies, short_years, time_of_day, plain_codes, called_total, two_sheets, same_names, hundred_times, units, percent, negative, future,
                                 end_first, swapped, near_rows, spelling, lost_zeros, missing_number)}


def build(split: str, name: str, seed: int, bad: bool) -> Case:
    b = Base(split, name + ("" if bad else "/ok"), seed)
    KINDS[name](b, bad)
    kind = "defect" if bad else "look_alike"
    if name == "two_sheets":
        import openpyxl
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Sales" if split == "dev" else "Bookings"
        sheet.append(list(b.shown))
        for i in range(b.n):
            sheet.append([b.shown[c][i] if c not in ("qty", "price", b.w["amount"]) else float(b.shown[c][i]) for c in b.shown])
        other = book.create_sheet("Codes" if bad else "Notes")
        if bad:
            other.append(["code", "meaning"])
            for i in range(40):
                other.append([f"Z{i}", f"meaning {i}"])
        out = io.BytesIO()
        book.save(out)
        return Case(name, kind, "t.xlsx", out.getvalue(), b.truth, b.at, b.gone)
    return Case(name, kind, "t.csv", _csv(b.shown, ";" if name == "decimal_comma" and bad else ","), b.truth, b.at, b.gone)


def cases(split: str, seeds: int = SEEDS) -> list:
    return [build(split, name, seed, bad) for name in KINDS for seed in range(seeds) for bad in (True, False)]


def manifest() -> dict:
    """One hash for each split over every file, its truth and its places. An Excel file carries the time it was made, so its sheets are hashed."""
    out = {}
    for split in SPLIT:
        whole, all_cases = hashlib.sha256(), cases(split)
        for c in all_cases:
            whole.update(json.dumps([c.name, c.kind, c.file, c.truth, c.at, c.gone], ensure_ascii=False).encode())
            if c.file.endswith(".xlsx"):
                with zipfile.ZipFile(io.BytesIO(c.data)) as z:
                    whole.update(b"".join(z.read(n) for n in sorted(z.namelist()) if n.startswith("xl/worksheets/")))
            else:
                whole.update(c.data)
        out[split] = {"cases": len(all_cases), "sha256": whole.hexdigest()}
    return out


def verify(path: str = MANIFEST) -> list:
    """The splits that are not as committed."""
    with open(path, encoding="utf-8") as f:
        kept = json.load(f)
    fresh = manifest()
    return [s for s in SPLIT if kept.get(s) != fresh[s]]


# ── judging ──────────────────────────────────────────────────────────────────

class Result(NamedTuple):
    cells: dict                 # {column: {raw row: value as text}}
    open: list                  # [(rule, column or "", raw rows or ())] a person is asked about


def same(a: str, b: str) -> bool:
    if a == b:
        return True
    try:
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(b))) and not (b[:1] == "0" and b[1:2].isdigit()) and not (a[:1] == "0" and a[1:2].isdigit())
    except ValueError:
        day = lambda t: t[:10] if len(t) > 10 and t[10:] in ("T00:00:00", " 00:00:00") else t
        return day(a) == day(b)


def key(column: str) -> str:
    return " ".join(column.split()).lower().replace(" ", "_")


def judge(case: Case, got: Result) -> tuple:
    """-> (what became of it, what a person can read about it)"""
    names, seen = {}, {}
    for c in case.truth:                        # the second of two equal names is name_2
        k = key(c)
        seen[k] = seen.get(k, 0) + 1
        names[c] = k if seen[k] == 1 else f"{k}_{seen[k]}"
    cell = lambda i, c: got.cells.get(names[c], {}).get(i)
    raw = {}
    if case.file.endswith(".csv"):
        import csv
        rows = list(csv.reader(io.StringIO(case.data.decode()), delimiter=";" if b";" in case.data.split(b"\n")[0] else ","))
        raw = {(i, c): rows[i + 1][j] for i in range(len(rows) - 1) for j, c in enumerate(case.truth)}
    rows_at, columns_at = {i for i, _ in case.at}, {names[c] for _, c in case.at if c}
    asked = [o for o in got.open if (o[1] in columns_at if columns_at and o[1] else True) and (not o[2] or rows_at & set(o[2]))]
    checked = [(i, c) for i, c in case.at if c] or [(i, c) for i, _ in case.at for c in case.truth]
    if case.kind == "look_alike":
        changed = [(i, c) for i, c in checked if cell(i, c) is None or not (same(cell(i, c), case.truth[c][i]) or cell(i, c) == raw.get((i, c)))]
        return ("changed" if changed else "asked" if asked else "untouched"), (changed or asked)[:3]
    if case.gone:
        left = [i for i in case.gone if any(i in v for v in got.cells.values())]
        return ("right" if not left else "asked" if asked else "silent"), asked[:2]
    wrong, left = [], []
    for i, c in checked:
        v = cell(i, c)
        if v is not None and same(v, case.truth[c][i]):
            continue
        (left if v in (None, "") or ((i, c) in raw and same(v, raw[i, c])) else wrong).append((i, c, v))
    return ("wrong" if wrong else "right" if not left else "asked" if asked else "silent"), (wrong or left)[:3]


def score(all_cases: list, run) -> dict:
    out = {"defect": {}, "look_alike": {}, "crashed": []}
    for case in all_cases:
        line = out[case.kind].setdefault(case.name, {"n": 0})
        line["n"] += 1
        try:
            verdict, why = judge(case, run(case))
        except Exception as e:  # noqa: BLE001 - a crash is a result
            verdict, why = "crashed", f"{type(e).__name__}: {e}"
            out["crashed"].append((case.name, case.kind, why))
        line[verdict] = line.get(verdict, 0) + 1
        line.setdefault("why", str(why)[:160]) if verdict not in ("right", "untouched") else None
    total = lambda kind, *what: sum(v.get(w, 0) for v in out[kind].values() for w in what)
    n, good = total("defect", "n"), total("look_alike", "n")
    judged = {k: v for k, v in out["look_alike"].items() if k not in MAY_ASK}
    good, false = sum(v["n"] for v in judged.values()), sum(v.get("asked", 0) for v in judged.values())
    out["sum"] = {"defects": n, "right": total("defect", "right"), "asked": total("defect", "asked"), "silent": total("defect", "silent"), "wrong": total("defect", "wrong"), "look_alikes": good,
                  "false_questions": false, "false_questions_upper": round(wilson(false, good)[1], 4), "changed": total("look_alike", "changed"), "crashed": len(out["crashed"])}
    return out


def render(r: dict, title: str) -> str:
    lines = [f"== look-alikes: {title} ==", f"{'defect':<18}{'n':>3} {'right':>6}{'asked':>6}{'silent':>7}{'wrong':>6}    | the correct look-alike: {'untouched':>9}{'asked':>6}{'changed':>8}"]
    for name in KINDS:
        d, k = r["defect"].get(name, {}), r["look_alike"].get(name, {})
        lines.append(f"{name:<18}{d.get('n', 0):>3} {d.get('right', 0):>6}{d.get('asked', 0):>6}{d.get('silent', 0):>7}{d.get('wrong', 0):>6}    |{'':>25}{k.get('untouched', 0):>9}{k.get('asked', 0):>6}{k.get('changed', 0):>8}")
    s = r["sum"]
    lines += [f"defects: {s['right']} right, {s['asked']} asked, {s['silent']} silent, {s['wrong']} wrong of {s['defects']}",
              f"look-alikes: {s['false_questions']} false questions of {s['look_alikes']} (at most {s['false_questions_upper']:.1%} with 95% certainty), {s['changed']} changed; {s['crashed']} cases crashed"]
    return "\n".join(lines + [f"  crashed: {c}" for c in r["crashed"][:6]])


# ── the two ways through the app ─────────────────────────────────────────────

def as_result(table, found, rows) -> Result:
    from evaluation.clean_adapter_legacy import cell_text
    return Result({str(c): {r: cell_text(v) for r, v in zip(rows, table[c])} for c in table.columns}, [(f.rule, f.column if f.rule not in ("total_label", "same_key") else "", f.rows) for f in found if f.waits])


def app(case: Case) -> Result:
    from evaluation.clean_adapter_app import table
    _, out, found, rows, _ = table(case.data, case.file)
    return as_result(out, found, rows)


def engine(case: Case) -> Result:
    from evaluation.clean_adapter_engine import cleaned
    done = cleaned(case.data, case.file)
    return as_result(done.frame(), done.plan.as_findings(), done.result.rows.tolist())


WAYS = {"app": app, "engine": engine}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Defects and their correct look-alikes")
    ap.add_argument("--adapter", default="app", choices=sorted(WAYS))
    ap.add_argument("--json")
    ap.add_argument("--manifest", choices=["build", "verify"], help="write or compare eval_data/clean_bench/MANIFEST_LOOK.json, without scoring")
    a = ap.parse_args(argv)
    if a.manifest == "build":
        with open(MANIFEST, "w", encoding="utf-8", newline="\n") as f:
            json.dump(manifest(), f, indent=1)
        return 0
    if a.manifest == "verify":
        bad = verify()
        print("MISMATCH in: " + ", ".join(bad) if bad else "verified: the look-alikes are as committed")
        return 1 if bad else 0
    r = score(cases("dev"), WAYS[a.adapter])
    print(render(r, f"{a.adapter} @ dev"))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(r, f, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
