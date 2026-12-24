"""
clean_plan.py - looks at a table of text and says what is certain and what a person has to say (sections 6, 10 and 11 of docs/design/cleaning-engine.md).

    plan(table, answers) -> Plan(ops, questions, findings)

`ops` is the list of operations that follows from the file and from the answers so far. Without answers it holds only what is automatic: there is one
reading, nothing is lost and it can be undone. Everything else is a Question with its choices. An answer is {question id: key of the choice}.
As long as a question about the format of a column waits, the column stays text. If only some cells wait, the others are read, and those
cells are blank with their text beside them.

A finding is said and waits for nobody. A rule that crashes is a finding too (findings.run), and the others go on.
No rule asks for the date of today, and the same file with the same answers always gives the same list.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from typing import NamedTuple

import numpy as np

from data_cleaning import clean_apply, date_text, findings, number_text
from data_cleaning.clean_ops import ROW, Op
from data_cleaning.cleaning import clean_names
from data_cleaning.findings import FOUND, Finding

UNREAD_SHARE = 0.05             # with more texts that cannot be read than this, the conversion is a question
MOST = 0.5                      # with fewer numbers or dates than this, the column is text and nothing is asked
KEEP = "keep"
MOST_WORDS = 20                 # with a question of their own in one column
OFF, ON = "off", "on"          # for an automatic step
MISSING = {"n/a", "na", "null", "none", "nan", "nat", "#n/a", "#null!", "#value!", "#ref!", "#div/0!", "#name?", "#num!"}
DASHES = {"-", "--", "\u2013", "\u2014"}
STAND_INS = {"-999", "-9999", "999", "9999", "999999", "9999999"}      # often written for "missing", and sometimes real
SMALL_WINDOW = 1930             # 30 to 99 are 1930 to 1999, 00 to 29 are 2000 to 2029
_WORDS = {"true": True, "yes": True, "y": True, "t": True, "1": True, "false": False, "no": False, "n": False, "f": False, "0": False}
_FOUR = re.compile(r"(?<!\d)(1[6-9]\d\d|2[01]\d\d)(?!\d)")


class Choice(NamedTuple):
    key: str
    words: str


class Question(NamedTuple):
    rule: str                   # as data_cleaning/notice.py names it
    column: str                 # "" for whole rows or the file
    words: str                  # one sentence, without a value from the file
    choices: tuple              # of Choice. KEEP is always one of them
    count: int                  # cells or rows it is about
    rows: tuple = ()            # the raw rows, when it is not about the whole column
    detail: tuple = ()          # what makes it another question of the same rule on the same column

    @property
    def id(self) -> str:
        return hashlib.sha256(repr((self.rule, self.column, self.detail)).encode()).hexdigest()[:16]


HEADER_ASKS = ("header", "two_level_header_suspected", "headerless")
SHEET, HEADER = Question("sheet", "", "", (), 1).id, Question("structure", "", "", (), 1, detail=("header",)).id


class Plan(NamedTuple):
    ops: list
    questions: list             # that wait
    findings: list              # that are only said, and rules that failed
    answered: list              # questions with an answer

    def as_findings(self) -> list:
        """For the notice beside every figure."""
        return [*self.findings, *(Finding(q.rule, FOUND, q.column, q.count, q.words, True, q.rows) for q in self.questions)]


class Look:
    """What is known of the whole file before any question is asked. It does not depend on answers, so many plans can use it."""

    def __init__(self, table):
        self.table, self.names = table, names_of(table)
        self.counts = [clean_apply.counted(c) for c in table.cells]
        years = {int(y) for counts in self.counts for t in list(counts)[:5000] if _as_date(t) for y in _FOUR.findall(t)}
        self.years = tuple(sorted(years))
        self.cells = [{t: number_text.read_cell(t) for t in counts} for counts in self.counts]
        comma = [_decimal_comma(cells) for cells in self.cells]
        self.comma = [table.layout.params["delimiter"] == ";" or any(comma[:j] + comma[j + 1:]) for j in range(len(comma))]


class _Sheet:
    """One plan in the making."""

    def __init__(self, look: Look, answers: dict):
        self.table, self.names, self.counts, self.cells, self.years, self.comma, self.answers = look.table, look.names, look.counts, look.cells, look.years, look.comma, answers
        self.ops, self.questions, self.findings, self.answered = [], [], [], []

    def ask(self, q: Question) -> str:
        """The key of the answer, or "" while it waits."""
        q = q._replace(choices=(*q.choices, Choice(KEEP, "Keep as it is")) if all(c.key != KEEP for c in q.choices) else q.choices)
        given = self.answers.get(q.id, "")
        if given and given in {c.key for c in q.choices}:
            self.answered.append(q)
            return given
        self.questions.append(q)
        return ""

    def rows(self, name: str, texts) -> tuple:
        """The raw rows whose cell in this column holds one of these texts."""
        cells = self.table.cells[self.names.index(name)]
        codes, uniques = clean_apply._distinct(cells)
        return tuple(np.flatnonzero(np.array([u.strip() in texts for u in uniques], dtype=bool)[codes]).tolist()) if len(uniques) else ()

    def say(self, rule: str, column: str, count: int, words: str) -> None:
        self.findings.append(Finding(rule, FOUND, column, count, words))


def names_of(table) -> list:
    names = clean_names(table.names)
    taken, out = set(), []
    for n in names:                                 # Name and name are one for a list of operations, STRASSE and straße too
        new, k = n or "column", 2
        while new.casefold() in taken:
            new, k = f"{n}_{k}", k + 1
        taken.add(new.casefold())
        out.append(new)
    return out


def step_of(op: Op) -> str:
    """Names an automatic step, so that it can be switched off and stays off when its parameters change a little."""
    return f"step:{op.name}:{hashlib.sha256(repr(op.columns).encode()).hexdigest()[:16]}"


def plan(table, answers: dict | None = None, look: Look | None = None, column: str | None = None) -> Plan:
    """`look`: the one of this table, when it is there already. `column`: only what is about this column."""
    s = _Sheet(look or Look(table), answers or {})
    s.ops += [table.layout, Op("name_columns", (), {"names": s.names})]
    done = []

    def rule(name, f, *args):
        before = (len(s.ops), len(s.questions), len(s.answered))
        out = findings.run(name, lambda: f(s, *args) or ())
        if any(x.result == findings.FAILED for x in out):       # what it left behind half done is taken back
            del s.ops[before[0]:], s.questions[before[1]:], s.answered[before[2]:]
            done.extend(x._replace(column=s.names[args[0]] if args else "") for x in out if x.result == findings.FAILED)
        return out
    if column is None:
        rule("structure", _structure)
    for j in range(len(s.names)) if column is None else [s.names.index(column)]:
        rule("spaces", _spaces, j)
        rule("types", _types, j)
    if column is None:
        rule("exact_copies", _copies)
    return Plan([o for o in s.ops if s.answers.get(step_of(o)) != OFF or o.name in ("use_layout", "name_columns")], s.questions, [*s.findings, *{(f.rule, f.column): f for f in done}.values()], s.answered)


# ── the file ─────────────────────────────────────────────────────────────────

def _structure(s: _Sheet) -> None:
    t = s.table
    for a in t.asks:
        if a["kind"] == "sheet":
            s.ask(Question("sheet", "", f"The workbook has {len(a['candidates'])} sheets with a table ({', '.join('“' + c['name'] + '”' for c in a['candidates'][:6])}). The one with the most rows is used until you choose.",
                           tuple(Choice(f"sheet:{c['name']}", f"Use “{c['name']}” ({c['rows']:,} rows)") for c in a["candidates"]), 1))
        elif a["kind"] in HEADER_ASKS:
            lines = [c["line"] for c in a["candidates"]]
            s.ask(Question("structure", "", "It is not clear which line holds the names of the columns.",
                           tuple(Choice(f"header:{n}", f"Line {n}") for n in lines) + (Choice("header:0", "No line: the file has no names"),), 1, detail=("header",)))
        else:
            words = {"ragged_breaker": "Many rows have more or fewer values than there are names.", "encoding": "The letters with accents may be wrong: the file is not UTF-8.",
                     "delimiter": "It is not clear which sign separates the columns.", "parse_error": "The file could not be read to its end."}.get(a["kind"], "The structure of the file has two readings.")
            s.ask(Question("structure", "", words, (), 1, detail=(a["kind"],)))
    place = {int(line): i for i, line in enumerate(t.lines)}
    for reason, rule, words in (("total_label_only", "total_label", "called “Total”, but the numbers are not the sum of the rows above"), ("possible_shift", "structure", "with fewer values than there are names"),
                                ("note_or_record", "structure", "at the end that may be a note")):
        rows = tuple(place[line] for line, why in t.flags if why == reason and line in place)
        if rows and s.ask(Question(rule, "", f"{len(rows):,} row{'s' if len(rows) > 1 else ''} {words}.", (Choice("aside", "Set aside"),), len(rows), rows, (reason, rows))) == "aside":
            s.ops.append(Op("set_aside_rows", (), {"where": [{"column": ROW, "op": "in", "value": list(rows)}], "reason": "total_row" if rule == "total_label" else "not_data"}))
    said = Counter(reason for _, reason, _ in t.aside)
    for reason, words in (("total_row", "total row"), ("footer_note", "note after the table"), ("repeated_header", "repeated header"), ("extra_field", "row with one value too many"), ("possible_shift", "row with values under wrong names")):
        if said[reason]:
            s.say("aside", "", said[reason], f"{said[reason]:,} {words}{'s' if said[reason] > 1 else ''} set aside.")
    moved = tuple(line for line, reason, _ in t.aside if reason in ("extra_field", "possible_shift"))
    if moved:                                           # no operation can put the values back: a person has to know, and may correct the file
        words = f"{len(moved):,} line{'s have' if len(moved) > 1 else ' has'} more or fewer values than there are names, so the values may stand under the wrong ones: not counted."
        s.ask(Question("structure", "", words, (Choice("out", "Leave them out"),), len(moved), detail=("moved", moved)))
    wrong = sum(1 for _, reason, adds in t.aside if reason == "total_row" and adds is False)
    if wrong:
        s.say("total_sum", "", wrong, f"{wrong} total row{'s' if wrong > 1 else ''} set aside {'are' if wrong > 1 else 'is'} not the sum of the rows above.")
    if t.renamed or s.names != clean_names(t.names):
        s.say("names", "", 1, "Several columns had the same name, so a number was added.")


def _copies(s: _Sheet) -> None:
    cells, n = s.table.cells, len(s.table)
    if n < 2:
        return
    import pandas as pd
    codes = pd.DataFrame({j: pd.factorize(c, use_na_sentinel=False)[0] for j, c in enumerate(cells)})
    again = codes.duplicated().to_numpy()
    if again.any():
        rows = tuple(np.flatnonzero(again).tolist())
        words = f"{len(rows):,} row{'s are' if len(rows) > 1 else ' is'} an exact copy of another one. They can be real: two equal sales."
        if s.ask(Question("exact_copies", "", words, (Choice("drop", "Keep only the first of each"),), len(rows), rows[:5000])) == "drop":
            s.ops.append(Op("drop_copies"))


# ── one column ───────────────────────────────────────────────────────────────

def _spaces(s: _Sheet, j: int) -> None:
    name, values = s.names[j], s.table.cells[j]
    codes = set(values.tolist())
    outer = {t for t in codes if t != t.strip()}
    if not outer:
        return
    filled = [t for t in values.tolist() if t.strip()]
    n = sum(1 for t in filled if t in outer)
    if len(filled) >= 20 and n >= 0.9 * len(filled) and len({len(t) for t in filled}) == 1 and len({len(t.strip()) for t in filled}) > 1:
        if s.ask(Question("spaces", name, f"Nearly all values of `{name}` have spaces around them and the same length, as codes of a fixed width have.", (Choice("trim", "Take the spaces away"),), n)) != "trim":
            return
    s.ops.append(Op("trim", (name,)))


def _as_date(t: str) -> bool:
    return any("0" <= c <= "9" for c in t) and any(clean_apply.date(t, {"order": o, "first_year": SMALL_WINDOW, "month_year": True}) is not None for o in ("day", "month"))


def _decimal_comma(cells: dict) -> bool:
    some = list(cells)[:200]
    read = [t for t in some if cells[t] is not None]
    return bool(read) and len(read) >= 0.8 * len(some) and number_text.read_column(read, known=cells).decimal == ","


def _types(s: _Sheet, j: int) -> None:
    name, counts, native = s.names[j], s.counts[j], s.table.native.get(j)
    if not counts:
        return
    tokens = [t for t in counts if t.lower() in MISSING]
    dashes = [t for t in counts if t in DASHES]
    rest = Counter({t: n for t, n in counts.items() if t.lower() not in MISSING and t not in DASHES})
    if native == "yes_no":
        s.ops.append(Op("parse_bool", (name,), {"yes": ["true"], "no": ["false"]}))
        return
    total = sum(rest.values())
    numbers = {t for t in rest if s.cells[j][t] is not None}
    n_numbers = sum(rest[t] for t in numbers)
    dates = {t for t in rest if t not in numbers and _as_date(t)}
    n_dates = sum(rest[t] for t in dates)
    if rest and native != "date" and n_numbers > MOST * total:
        if _numbers(s, j, name, rest, numbers, tokens, dashes, native):
            return
    elif rest and n_dates > MOST * total:
        if _dates(s, name, rest, dates, tokens, dashes):
            return
    elif rest and _yes_no(s, name, rest):
        return
    _text(s, name, rest + Counter({t: counts[t] for t in dashes}), [*tokens, *dashes])


def _blank_tokens(s: _Sheet, name: str, tokens: list) -> None:
    """In a column of numbers or dates N/A can only mean that there is none."""
    if tokens:
        s.ops.append(Op("set_blank", (name,), {"tokens": tokens}))


def _numbers(s: _Sheet, j: int, name: str, rest: Counter, numbers: set, tokens: list, dashes: list, native) -> bool:
    """True when the column is settled: read, or waiting for an answer."""
    total = sum(rest.values())
    if native != "number" and sum(rest[t] for t in numbers) >= 0.95 * total and (why := number_text.looks_like_codes(numbers)):
        s.ops.append(Op("keep_text", (name,)))
        s.say("codes", name, total, f"`{name}` holds codes and not quantities ({why}), so it stays text.")
        return True
    read = number_text.read_column(Counter({t: rest[t] for t in numbers}), s.comma[j] and native != "number", s.cells[j])
    decimal, unread = "." if native == "number" else read.decimal, set()
    if read.question == "mixed" and native != "number":
        only = {d: {t for t in numbers if read.cells[t].value(d) is None} for d in ".,"}
        few = min(".,", key=lambda d: sum(rest[t] for t in only[d]))
        if sum(rest[t] for t in only[few]) <= UNREAD_SHARE * total:
            decimal, unread = few, only[few]
    if decimal is None:
        words, first, second = {"list": ("can be two numbers in one cell (1,2) or one number with a decimal comma", ("comma", "The comma is the decimal sign"), None),
                                "mixed": ("use both the comma and the stop as decimal sign", ("point", "The stop is the decimal sign (12.50)"), ("comma", "The comma is the decimal sign (12,50)")),
                                "decimal": ("can be thousands (1,200) or decimals (1.2)", ("point", "1,200 is twelve hundred"), ("comma", "1,200 is one and a fifth"))}[read.question]
        answer = s.ask(Question("decimal_sign", name, f"The numbers in `{name}` {words}.", tuple(Choice(*c) for c in (first, second) if c), total, detail=(read.question,)))
        if answer in ("", KEEP):
            return True
        decimal = "." if answer == "point" else ","
    cells = {t: c for t, c in read.cells.items() if t not in unread and c.value(decimal) is not None}
    named = Counter()
    for t, c in cells.items():
        named[c.currency] += rest[t]
    coins = sorted(c for c in named if c)
    if len(coins) > 1:
        answer = s.ask(Question("currencies", name, f"`{name}` holds {len(coins)} currencies ({', '.join(coins)}), so it cannot be added up.", (Choice("split", "Split it into an amount and a currency"),), total))
        if answer == "split":
            _blank_tokens(s, name, tokens)
            s.ops.append(Op("split_currency", (name,), {"decimal": decimal}))
        return True
    percents = {t for t, c in cells.items() if c.percent}
    in_percent = sum(rest[t] for t in percents) > 0.4 * total
    unsure = {t for t, c in cells.items() if not c.percent and 0 < abs(c.value(decimal) or 1) < 1} if in_percent else percents if percents else set()
    n_unsure = sum(rest[t] for t in unsure | unread)
    lost = total - sum(rest[t] for t in cells)          # what no reading explains
    use_percent = in_percent
    if n_unsure:
        what = "percentages and plain numbers" if unsure else "both decimal signs"
        options = (Choice("read", "0.15 means 0.15%" if in_percent else "Read 5% as 5"), Choice("blank", "Leave those cells blank"))[not unsure:]
        q = Question("percent_or_number" if unsure else "number_reading", name, f"`{name}` has {what}: {n_unsure:,} value{'s' if n_unsure > 1 else ''} can be read in two ways.", options, n_unsure, s.rows(name, unsure | unread), ("percent",) if unsure else ("sign",))
        answer = s.ask(q)
        if n_unsure > 0.2 * total and answer == "":
            return True
        if answer == KEEP and n_unsure > UNREAD_SHARE * total:
            s.ops.append(Op("keep_text", (name,)))
            return True
        if answer == "read":
            unsure, use_percent = set(), True
    params = {"decimal": decimal, "currency": coins[0] if coins else "", "percent": use_percent, "words": any(c.scale != 1 for c in cells.values()), "unread": sorted(unsure | unread)}
    if lost > UNREAD_SHARE * total:
        q = Question("unread_text", name, f"{lost:,} of {total:,} texts in `{name}` are not numbers. Read as numbers, they are blank with their text beside them.", (Choice("read", "Read the others as numbers"),), lost, s.rows(name, {t for t in rest if t not in cells}))
        if s.ask(q) != "read":
            return True
    elif lost:
        s.say("unread_text", name, lost, f"{lost:,} text{'s' if lost > 1 else ''} in `{name}` {'are' if lost > 1 else 'is'} not a number: blank, with the text beside it.")
    if dashes:
        n = sum(s.counts[j][t] for t in dashes)
        answer = s.ask(Question("dash", name, f"{n:,} cell{'s' if n > 1 else ''} of `{name}` hold{'' if n > 1 else 's'} only a dash, which can mean zero or missing.", (Choice("zero", "It means 0"), Choice("blank", "It means missing")), n, s.rows(name, set(dashes))))
        if answer == "zero":
            params["zero"] = dashes
        elif answer == "blank":
            tokens = [*tokens, *dashes]
    stands = sorted(t for t in rest if t in STAND_INS and _stands_out(t, cells, rest, decimal))
    if stands:
        n = sum(rest[t] for t in stands)
        q = Question("placeholder_number", name, f"{n:,} cell{'s' if n > 1 else ''} of `{name}` hold{'' if n > 1 else 's'} {' or '.join(stands)}, which often stands for “missing”.", (Choice("blank", "It means missing"),), n, s.rows(name, set(stands)), tuple(stands))
        if s.ask(q) == "blank":
            tokens = [*tokens, *stands]
    _blank_tokens(s, name, tokens)
    s.ops.append(Op("parse_number", (name,), params))
    if read.note == "thousands":
        s.say("thousands", name, total, f"1,200 in `{name}` was read as twelve hundred.")
    if coins and named[""]:
        s.say("no_currency", name, named[""], f"{named['']:,} number{'s' if named[''] > 1 else ''} in `{name}` {'have' if named[''] > 1 else 'has'} no currency beside {'them' if named[''] > 1 else 'it'}, the others have {coins[0]}.")
    return True


def _stands_out(token: str, cells: dict, rest: Counter, decimal: str) -> bool:
    """999 among ages. Among incomes from 1,000 to 90,000 it is a number like the others. -999 and 999999 are asked about wherever they are."""
    if token not in ("999", "9999"):
        return True
    value = float(token)
    others = [abs(float(c.value(decimal))) for t, c in cells.items() if t not in STAND_INS]
    return bool(others) and value > 3 * max(others) and (rest[token] > 1 or value > 10 * max(others))


def _dates(s: _Sheet, name: str, rest: Counter, dates: set, tokens: list, dashes: list) -> bool:
    total = sum(rest.values())
    parts = {t: m for t in dates if (m := clean_apply._NUMERIC_DATE.fullmatch(" ".join(t.split())))}
    first, second = any(int(m[1]) > 12 for m in parts.values()), any(int(m[2]) > 12 for m in parts.values())
    both = {t for t, m in parts.items() if m[1] != m[2] and int(m[1]) <= 12 and int(m[2]) <= 12}
    order = "day" if first else "month" if second else "none"
    if first and second or (both and order == "none"):
        words = f"`{name}` has dates with the day first and dates with the month first." if first and second else f"The dates in `{name}` can be read with the day first or with the month first."
        n = sum(rest[t] for t in (parts if first and second else both))
        rest_blank = " The others are blank, with their text beside them." if first and second else ""
        answer = s.ask(Question("date_order", name, words, (Choice("day", f"Day first: 03/04 is the 3rd of April.{rest_blank}"), Choice("month", f"Month first: 03/04 is the 4th of March.{rest_blank}")), n, s.rows(name, set(parts) if first and second else both), ("mixed",) if first and second else ()))
        if answer == "" and n > UNREAD_SHARE * total or answer == KEEP:
            return True
        order = answer or order
    kinds = {t: date_text.classify(" ".join(t.split()), (SMALL_WINDOW + 10, SMALL_WINDOW + 89)) for t in dates - set(parts)}
    short = {t: int(m[3]) for t, m in parts.items() if len(m[3]) == 2}
    short |= {t: int(re.findall(r"\d+", re.sub(r"[T ]+\d{1,2}:.*$", "", t))[-1]) for t in kinds if clean_apply._two_digits(" ".join(t.split()))}
    months = {t: k[3] for t, k in kinds.items() if k[0] == date_text.TWO_DIGIT}
    window, month_year = 0, False
    if months:
        plain = {t: (k[0], k[1], k[2], k[3]) for t, k in kinds.items()}
        month_year = bool(date_text._month_year_pattern(plain))
        if not month_year:
            n = sum(rest[t] for t in months)
            answer = s.ask(Question("date_reading", name, f"{n:,} value{'s' if n > 1 else ''} in `{name}` such as May-25 can be a month of a year or a day of a month.", (Choice("month", "A month and a year"),), n, s.rows(name, set(months)), ("month_year",)))
            if answer == "" and n > UNREAD_SHARE * total or answer == KEEP and n > UNREAD_SHARE * total:
                return True
            month_year = answer == "month"
    numbers = {**short, **(months if month_year else {})}
    if numbers:
        window = _window(set(numbers.values()), s.years)
        if not window:
            n = sum(rest[t] for t in numbers)
            q = Question("date_reading", name, f"{n:,} date{'s' if n > 1 else ''} in `{name}` {'have' if n > 1 else 'has'} a year of two digits that fits two centuries.",
                         (Choice("1930", "From 1930 to 2029"), Choice("2000", "From 2000 to 2099"), Choice("1900", "From 1900 to 1999")), n, s.rows(name, set(numbers)), ("century",))
            answer = s.ask(q)
            if answer in ("", KEEP) and n > UNREAD_SHARE * total:
                return True
            window = int(answer) if answer not in ("", KEEP) else 0
    params = {"order": order, "first_year": window, "month_year": month_year}
    lost = total - sum(rest[t] for t in dates)
    impossible = sum(rest[t] for t in dates if clean_apply.date(t, params) is None and t not in numbers and t not in months and t not in both)
    agreed = sum(rest[t] for t, m in parts.items() if int(m[1 if order == "month" else 2]) > 12) if first and second and order != "none" else 0
    lost += impossible
    if lost - agreed > UNREAD_SHARE * total:
        if s.ask(Question("unread_text", name, f"{lost:,} of {total:,} texts in `{name}` are not dates. Read as dates, they are blank with their text beside them.", (Choice("read", "Read the others as dates"),), lost, s.rows(name, set(rest) - dates))) != "read":
            return True
    elif lost:
        s.say("unread_text", name, lost, f"{lost:,} text{'s' if lost > 1 else ''} in `{name}` {'are' if lost > 1 else 'is'} not a date: blank, with the text beside it.")
    _blank_tokens(s, name, [*tokens, *dashes])          # a dash in a column of dates cannot be zero
    s.ops.append(Op("parse_date", (name,), params))
    return True


def _window(two: set, years: tuple) -> int:
    """The first of the hundred years that the numbers of two digits belong to. 0: two centuries are likely."""
    if years:
        fits = [date_text.two_digit_year(y, years) for y in two]
        low, high = min(years) - date_text.MAX_YEAR_SPREAD, max(years) + date_text.MAX_YEAR_SPREAD
        if all(f is not None and low <= f <= high for f in fits) and max(fits) - min(fits) < 100:
            start = min(fits) // 10 * 10
            return start if max(fits) < start + 100 else max(fits) - 99
    return SMALL_WINDOW if max(two) < SMALL_WINDOW - 1900 else 0


def _yes_no(s: _Sheet, name: str, rest: Counter) -> bool:
    seen = {t.lower() for t in rest}
    if seen == {"true", "false"} or seen in ({"true"}, {"false"}):
        s.ops.append(Op("parse_bool", (name,), {"yes": [t for t in rest if t.lower() == "true"] or ["true"], "no": [t for t in rest if t.lower() == "false"] or ["false"]}))
        return True
    if not seen <= set(_WORDS) or seen <= {"1", "0"} or {_WORDS[t] for t in seen} != {True, False} or len(seen) < 3:
        return False
    q = Question("yes_no", name, f"`{name}` says yes and no in {len(seen)} ways.", (Choice("read", "Read them as yes and no"),), sum(rest.values()), s.rows(name, set(rest)))
    answer = s.ask(q)
    if answer != "read":                                # waiting or kept: there is no second question about the same words
        return True
    s.ops.append(Op("parse_bool", (name,), {"yes": [t for t in rest if _WORDS[t.lower()]], "no": [t for t in rest if not _WORDS[t.lower()]]}))
    return True


def _text(s: _Sheet, name: str, rest: Counter, tokens: list) -> None:
    """A column that stays text. Nothing in it is changed without an answer."""
    if tokens and rest:
        n = sum(s.counts[s.names.index(name)][t] for t in tokens)
        q = Question("placeholder_text", name, f"{n:,} cell{'s' if n > 1 else ''} of `{name}` hold{'' if n > 1 else 's'} {'a word such as N/A' if any(t not in DASHES for t in tokens) else 'only a dash'}, which can mean missing or be a value.", (Choice("blank", "It means missing"),), n, s.rows(name, set(tokens)), tuple(sorted(tokens)))
        if s.ask(q) == "blank":
            s.ops.append(Op("set_blank", (name,), {"tokens": tokens}))
    forms, letters = {}, defaultdict(Counter)
    for t, n in rest.items():
        letters[unicodedata.normalize("NFC", t)][t] += n
    for same, seen in letters.items():                  # one letter written as one sign or as two: the same word
        if len(seen) > 1:
            best = same if same in seen else max(seen, key=lambda t: (seen[t], t))
            forms |= {t: best for t in seen if t != best}
    groups = defaultdict(Counter)
    for t, n in rest.items():
        t = forms.get(t, t)
        words = " ".join(t.split())
        if len(words) > 3 and words[-1] == "." and words[-2].isalpha():         # Completed. and Completed. Not C. and C, and not A+
            words = words[:-1]
        groups[words.casefold() if t.isascii() else words][t] += n
    if len(groups) <= 1000 and len(groups) <= max(10, 0.5 * sum(rest.values())):
        pairs = []                                      # one question for each word, so that each has its own tick
        for seen in groups.values():
            if len(seen) > 1:
                best = max(sorted(seen), key=lambda x: (seen[x], x))
                pairs.append(({t: best for t in seen if t != best}, sum(n for t, n in seen.items() if t != best)))
        pairs.sort(key=lambda p: (-p[1], sorted(p[0])))
        if len(pairs) > MOST_WORDS:
            more = pairs[MOST_WORDS:]
            pairs = [*pairs[:MOST_WORDS], ({t: b for p, _ in more for t, b in p.items()}, sum(n for _, n in more))]
        for joined, n in pairs:
            words = len(joined)
            q = Question("spelling", name, f"{words:,} value{'s' if words > 1 else ''} of `{name}` differ{'' if words > 1 else 's'} from another one only in capital letters, spaces or a full stop.",
                         (Choice("join", "Write them the same way"),), n, s.rows(name, set(joined)), tuple(sorted(joined.items())))
            if s.ask(q) == "join":
                forms = {**{t: joined.get(best, best) for t, best in forms.items()}, **joined}
    if forms:
        s.ops.append(Op("map_values", (name,), {"mapping": forms}))
