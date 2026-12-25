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

from data_cleaning import clean_apply, clean_detect, date_text, findings, number_text
from data_cleaning.clean_ops import ROW, Op
from data_cleaning.cleaning import clean_names
from data_cleaning.findings import FOUND, Finding
from security import pii_redaction

UNREAD_SHARE = 0.05             # with more texts that cannot be read than this, the conversion is a question
MOST = 0.5                      # with fewer numbers or dates than this, the column is text and nothing is asked
KEEP = "keep"
LONGEST_NAME = 200
MOST_WORDS = 20                 # with a question of their own in one column
OFF, ON = "off", "on"          # for an automatic step
MISSING = {"n/a", "na", "null", "none", "nan", "nat", "#n/a", "#null!", "#value!", "#ref!", "#div/0!", "#name?", "#num!"}
DASHES = {"-", "--", "\u2013", "\u2014"}
NO_VALUE = {"unknown", "not known", "not available", "not applicable", "not specified", "unspecified", "not provided", "not given", "not recorded", "not set", "undefined", "missing", "blank", "empty", "nil", "tbd", "tba", "tbc",
            "to be determined", "no data", "no value", "no information", "no answer", "n a", "n\\a", "\\n", "unbekannt", "inconnu", "desconocido", "sconosciuto", "desconhecido"}       # as a whole cell, and sometimes a value
_ONLY_SIGNS = re.compile(r"\?+|\.+|…|\*+|_+|#+|-{3,}|x{3,}", re.I)
ALWAYS = {-999.0, -9999.0, 999999.0, 9999999.0}         # often written for "missing", and sometimes real: asked about wherever they are
NO_DAY = {(1, 1, 1), (1601, 1, 1), (1753, 1, 1), (1800, 1, 1), (1899, 12, 30), (1899, 12, 31), (1900, 1, 1), (1970, 1, 1)}        # where programs begin to count. A day that is far ahead is asked about in clean_detect.py
_BEGINS = re.compile("0001|1601|1753|1800|1899|1900|1970")
FAR = 5                         # years from every other date
SMALL_WINDOW = 1930             # 30 to 99 are 1930 to 1999, 00 to 29 are 2000 to 2029
PAIRS = (("yes", "no"), ("y", "n"), ("true", "false"), ("t", "f"), ("1", "0"), ("on", "off"), ("enabled", "disabled"), ("ja", "nein"), ("oui", "non"), ("s\u00ed", "no"), ("si", "no"), ("sim", "n\u00e3o"),
         ("\u2713", "\u2717"), ("\u2714", "\u2718"), ("\u2611", "\u2610"))      # each a way to say yes and no. S and N alone can be south and north
_WORDS = {w: yes for pair in PAIRS for w, yes in zip(pair, (True, False))}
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
    place: str = ""             # TextTable.place: the same words about another sheet are another question

    @property
    def id(self) -> str:
        """Two questions compare with a file from before, which may be gone one day. Their id and the key of the choice say all that is needed."""
        return at(self._id(), self.place)

    def _id(self) -> str:
        if self.rule == "renamed":
            return f"rename:{self.column}"
        if self.rule == "spelling" and self.detail[:1] == ("like",):
            return f"like:{self.column}:{self.detail[1]}"
        return hashlib.sha256(repr((self.rule, self.column, self.detail)).encode()).hexdigest()[:16]


def at(key: str, place: str) -> str:
    return f"{key}@#{place}" if place else key


def here(answers: dict, table) -> dict:
    """The answers for this sheet and this line of names, by the ids that they have in the file as it is found. Those about the sheet and the line itself always count."""
    place, end = table.place, f"@#{table.place}"
    own = {q.removesuffix(end): c for q, c in answers.items() if q.endswith(end)} if place else {q: c for q, c in answers.items() if not _ELSEWHERE.search(q)}
    own.pop(HEADER, None)
    return {**own, **{q: answers[k] for q, k in ((SHEET, SHEET), (HEADER, at(HEADER, table.sheet_place))) if k in answers}}


_ELSEWHERE = re.compile(r"@#[0-9a-f]{8}$")
HEADER_ASKS = ("header", "two_level_header_suspected", "headerless")
SHEET, HEADER = Question("sheet", "", "", (), 1).id, Question("structure", "", "", (), 1, detail=("header",)).id


# About how a column or the file is written, or about words: it does not matter how many cells there are.
ANY_NUMBER = {"date_order", "decimal_sign", "currencies", "spelling", "units", "yes_no", "sheet", "structure", "lost_zeros"}


class Known(NamedTuple):
    """What is known from the files before, of a regular table (data_cleaning/clean_recipe.py)."""
    answers: list = []          # of {"rule", "column", "detail", "choice"}
    columns: list = []          # of dicts: how each column looks when nothing is wrong
    pairs: list = []            # of [column, value, value]: what the AI thinks is the same (clean_ai.py). Each becomes a question, never an operation


class Plan(NamedTuple):
    ops: list
    questions: list             # that wait
    findings: list              # that are only said, and rules that failed
    answered: list              # questions with an answer
    carried: list = []          # [(question, choice)] of these: the answer was given for a file before

    def as_findings(self) -> list:
        """For the notice beside every figure."""
        return [*self.findings, *(Finding(q.rule, FOUND, q.column, q.count, q.words, True, q.rows) for q in self.questions)]


class Look:
    """What is known of the whole file before any question is asked. It does not depend on answers, so many plans can use it."""

    def __init__(self, table, answers: dict | None = None):
        self.table, self.found = table, names_of(table)
        self.names = _renamed(self.found, here(answers or {}, table))
        self.counts = [clean_apply.counted(c) for c in table.cells]
        self.typed, self.seen_values, self.first = {}, {}, None          # for the checks of values: see _values
        years = {int(y) for counts in self.counts for t in list(counts)[:5000] if _as_date(t) for y in _FOUR.findall(t)}
        self.years = tuple(sorted(years))
        self.cells = [_Read((t, c) for t in counts if (c := number_text.read_cell(t)) is not None) for counts in self.counts]
        comma = [_decimal_comma(counts, cells) for counts, cells in zip(self.counts, self.cells)]
        self.comma = [table.layout.params["delimiter"] == ";" or any(comma[:j] + comma[j + 1:]) for j in range(len(comma))]


class _Sheet:
    """One plan in the making."""

    def __init__(self, look: Look, answers: dict, known: Known):
        self.look, self.found, self.known, self.carried = look, look.found, known, []
        self.usual = {c["name"]: c for c in known.columns}
        self.table, self.names, self.counts, self.cells, self.years, self.comma, self.answers = look.table, look.names, look.counts, look.cells, look.years, look.comma, here(answers, look.table)
        self.ops, self.questions, self.findings, self.answered = [], [], [], []

    def ask(self, q: Question) -> str:
        """The key of the answer, or "" while it waits."""
        q = q._replace(choices=(*q.choices, Choice(KEEP, "Keep as it is")) if all(c.key != KEEP for c in q.choices) else q.choices)
        given = self.answers.get(q.id, "")
        q = q._replace(place={SHEET: "", HEADER: self.table.sheet_place}.get(q.id, self.table.place))
        if not given and (given := self._before(q)):
            self.carried.append((q, given))
        if given and given in {c.key for c in q.choices}:
            self.answered.append(q)
            return given
        self.questions.append(q)
        return ""

    def _before(self, q: Question) -> str:
        """The answer to the same question about a file before. Values have to be among those it was given for; anything else has to be equal."""
        for a in self.known.answers:
            if (a["rule"], a["column"]) == (q.rule, q.column) and _same(q, a["detail"]) and a["choice"] in {c.key for c in q.choices} and self._as_many(q, a):
                return a["choice"]
        return ""

    def _as_many(self, q: Question, a: dict) -> bool:
        """An answer about some cells was given for a share of the rows. For many more of them a person is asked again."""
        return q.rule in ANY_NUMBER or q.count <= max(UNREAD_SHARE, 3 * a.get("share", 0)) * len(self.table)

    def rows(self, name: str, texts) -> tuple:
        """The raw rows whose cell in this column holds one of these texts."""
        cells = self.table.cells[self.names.index(name)]
        codes, uniques = clean_apply._distinct(cells)
        return tuple(np.flatnonzero(np.array([u.strip() in texts for u in uniques], dtype=bool)[codes]).tolist()) if len(uniques) else ()

    def say(self, rule: str, column: str, count: int, words: str) -> None:
        self.findings.append(Finding(rule, FOUND, column, count, words))


def general(q: Question) -> list | None:
    """What makes it the same question in another file. None: it is about rows of this file only."""
    if q.rule == "structure" and q.detail[:1] != ("header",) or q.rule in ("renamed", "percent_scale") or q.detail[:1] in (("like",), ("rows",)):         # 15 beside 0.15 was a slip once, and 3 beside 0.15 can be 300%
        return None
    if q.rule == "total_label":
        return [q.detail[0]]
    return [list(d) if isinstance(d, tuple) else d for d in q.detail]


def _same(q: Question, detail: list) -> bool:
    if (mine := general(q)) is None:
        return False
    if q.rule == "spelling":                            # the two were one word in that answer. That both were in it is not enough: it can be about many words
        word = {t: b for _, b in detail for t in (b,)} | {t: b for t, b in detail}
        return all(t in word and word[t] == word.get(b) for t, b in mine)
    return set(mine) <= set(detail) if q.rule in ("placeholder_number", "placeholder_text") else mine == detail


def _renamed(names: list, answers: dict) -> list:
    """With the answers “yes, that is the old column”. A name that would be there twice is not given."""
    out = [a if (a := answers.get(f"rename:{n}", KEEP)) != KEEP else n for n in names]
    return out if len({n.casefold() for n in out}) == len(out) else names


def names_of(table) -> list:
    names = [n[:LONGEST_NAME] for n in clean_names(table.names)]
    taken, out = set(), []
    for n in names:                                 # Name and name are one for a list of operations, STRASSE and straße too
        new, k = n or "column", 2
        while new.casefold() in taken:
            new, k = f"{n}_{k}", k + 1
        taken.add(new.casefold())
        out.append(new)
    return out


def step_of(op: Op, place: str = "") -> str:
    """Names an automatic step, so that it can be switched off and stays off when its parameters change a little."""
    return at(f"step:{op.name}:{hashlib.sha256(repr(op.columns).encode()).hexdigest()[:16]}", place)


def plan(table, answers: dict | None = None, look: Look | None = None, column: str | None = None, known: Known = Known()) -> Plan:
    """`look`: the one of this table, when it is there already. `column`: only what is about this column. `known`: from the files before."""
    s = _Sheet(look or Look(table, answers), answers or {}, known)
    s.ops += [table.layout, Op("name_columns", (), {"names": s.names})]
    done = []

    def rule(name, f, *args):
        before = (len(s.ops), len(s.questions), len(s.answered), len(s.carried))
        out = findings.run(name, lambda: f(s, *args) or ())
        if any(x.result == findings.FAILED for x in out):       # what it left behind half done is taken back
            del s.ops[before[0]:], s.questions[before[1]:], s.answered[before[2]:], s.carried[before[3]:]
            done.extend(x._replace(column=s.names[args[0]] if args else "") for x in out if x.result == findings.FAILED)
        return out
    if column is None:
        rule("structure", _structure)
        rule("renamed", _renames)
    for j in range(len(s.names)) if column is None else [s.names.index(column)]:
        rule("spaces", _spaces, j)
        rule("types", _types, j)
    if column is None:
        rule("exact_copies", _copies)
        rule("value_checks", _values)
    else:                                               # what was found in the whole table is not looked for again
        for a in s.look.first or ():
            if a.column == column:
                _ask_value(s, a)
    return Plan([o for o in s.ops if s.answers.get(step_of(o)) != OFF or o.name in ("use_layout", "name_columns")], s.questions, [*s.findings, *{(f.rule, f.column): f for f in done}.values()], s.answered, s.carried)


# ── the file ─────────────────────────────────────────────────────────────────

def _structure(s: _Sheet) -> None:
    t = s.table
    for a in t.asks:
        if a["kind"] == "sheet":
            s.ask(Question("sheet", "", f"The workbook has {len(a['candidates'])} sheets with a table ({', '.join('“' + c['name'] + '”' for c in a['candidates'][:6])}). The one with the most rows is used until you choose.",
                           tuple(Choice(f"sheet:{c['name']}", f"Use “{c['name']}” ({c['rows']:,} rows)") for c in a["candidates"]), 1))
        elif a["kind"] == "formulas":
            n = a["count"]
            s.ask(Question("structure", "", f"{n:,} cell{'s hold formulas whose results are' if n > 1 else ' holds a formula whose result is'} not in the file: blank. Open it in Excel, save it, and add it again.", (), n, detail=("formulas",)))
        elif a["kind"] == "quotes":
            n, first = a["count"], a["candidates"][0]["line"]
            s.ask(Question("structure", "", f"{n:,} line{'s of the file stand' if n > 1 else ' of the file stands'} inside one value, because of a single quotation mark in line {first:,}: not counted as rows. "
                           "Take the mark out of the file and add it again.", (), n, detail=("quotes",)))
        elif a["kind"] in HEADER_ASKS:
            lines = [c["line"] for c in a["candidates"]]
            words = f"{a['above']:,} row{'s' if a['above'] > 1 else ''} above the names of the columns look{'' if a['above'] > 1 else 's'} like data and {'are' if a['above'] > 1 else 'is'} not counted." if a.get("above") else "It is not clear which line holds the names of the columns."
            s.ask(Question("structure", "", words,
                           tuple(Choice(f"header:{n}", f"Line {n}") for n in lines) + (Choice("header:0", "No line: the file has no names"),), 1, detail=("header",)))
        else:
            words = {"ragged_breaker": "Many rows have more or fewer values than there are names.", "encoding": "The letters may be wrong: the file is not UTF-8, and they do not look like words. Save it as CSV (UTF-8) and add it again.",
                     "delimiter": "It is not clear which sign separates the columns.", "parse_error": "The file could not be read to its end."}.get(a["kind"], "The structure of the file has two readings.")
            s.ask(Question("structure", "", words, (), 1, detail=(a["kind"],)))
    place = {int(line): i for i, line in enumerate(t.lines)}
    for reason, rule, words in (("total_label_only", "total_label", "called “Total”, but the numbers are not the sum of the rows above"), ("possible_shift", "structure", "with fewer values than there are names"),
                                ("note_or_record", "structure", "at the end that may be a note")):
        rows = tuple(place[line] for line, why in t.flags if why == reason and line in place)
        if rows and s.ask(Question(rule, "", f"{len(rows):,} row{'s' if len(rows) > 1 else ''} {words}.", (Choice("aside", "Set aside"),), len(rows), rows, (reason, rows))) == "aside":
            s.ops.append(Op("set_aside_rows", (), {"where": [{"column": ROW, "op": "in", "value": list(rows)}], "reason": "total_row" if rule == "total_label" else "not_data"}))
    said = Counter(reason for _, reason, _ in t.aside)
    for reason, words in (("total_row", "total row"), ("footer_note", "note after the table"), ("repeated_header", "repeated header"), ("above_names", "row above the names"), ("extra_field", "row with one value too many"), ("possible_shift", "row with values under wrong names")):
        if said[reason]:
            s.say("aside", "", said[reason], f"{said[reason]:,} {words}{'s' if said[reason] > 1 else ''} set aside.")
    moved = tuple(line for line, reason, _ in t.aside if reason in ("extra_field", "possible_shift"))
    if moved:                                           # no operation can put the values back: a person has to know, and may correct the file
        words = f"{len(moved):,} line{'s have' if len(moved) > 1 else ' has'} more or fewer values than there are names, so the values may stand under the wrong ones: not counted."
        s.ask(Question("structure", "", words, (Choice("out", "Leave them out"),), len(moved), detail=("moved", moved)))
    wrong = sum(1 for _, reason, adds in t.aside if reason == "total_row" and adds is False)
    if wrong:
        s.say("total_sum", "", wrong, f"{wrong} total row{'s' if wrong > 1 else ''} set aside {'are' if wrong > 1 else 'is'} not the sum of the rows above.")
    if t.renamed or s.found != [n[:LONGEST_NAME] for n in clean_names(t.names)]:
        s.say("names", "", 1, "Several columns had the same name, so a number was added.")
    if any(len(n) > LONGEST_NAME for n in t.names):
        s.say("names", "", 1, f"The name of a column was longer than {LONGEST_NAME} letters and was cut.")


def _values(s: _Sheet) -> None:
    """Values that were read and look wrong (clean_detect.py). It needs the columns as the operations so far leave them, each worked out once."""
    ours = defaultdict(list)
    for o in s.ops:
        if len(o.columns) == 1 and s.answers.get(step_of(o)) != OFF:
            ours[o.columns[0]].append(o)
    waits = [q for q in s.questions if q.column and q.rule in ("placeholder_number", "placeholder_text", "number_reading", "percent_or_number")]         # those cells are asked about already
    key = (*(tuple(o.id for o in ours[n]) for n in s.names), tuple(q.id for q in waits))
    if key not in s.look.seen_values:
        columns = {}
        for j, n in enumerate(s.names):
            if (j, key[j]) not in s.look.typed:
                s.look.typed[j, key[j]] = clean_apply.run_columns({n: s.table.cells[j]}, ours[n]).columns[n]
            columns[n] = s.look.typed[j, key[j]]
        s.look.seen_values[key] = clean_detect.candidates(s.names, columns, dict(zip(s.names, s.table.cells)), s.table.day, {(q.column, r) for q in waits for r in q.rows})
    asked, said = s.look.seen_values[key]
    if s.look.first is None:
        s.look.first = asked
    for a in asked:
        _ask_value(s, a)
    for x in said:
        s.say(*x)


def _ask_value(s: _Sheet, a) -> None:
    answer = s.ask(Question(a.rule, a.column, a.words, tuple(Choice(k, w) for k, w, _ in a.choices), len(a.rows), a.rows, a.detail))
    for op in next((ops for k, _, ops in a.choices if k == answer), ()):
        if op.name == "convert_unit":                   # it reads the texts itself
            s.ops = [o for o in s.ops if o.columns != op.columns or o.name not in ("keep_text", "map_values")]
        s.ops.append(op)


def _shape(s: _Sheet, j: int) -> tuple:
    """(number, date or text, the usual size or the values) of a column as it is in the file."""
    counts = s.counts[j]
    rest = {t: n for t, n in counts.items() if t.lower() not in MISSING and t not in DASHES}
    total = sum(rest.values())
    sizes = sorted(abs(float(v)) for t in rest if s.cells[j][t] is not None and (v := s.cells[j][t].point if s.cells[j][t].point is not None else s.cells[j][t].comma) is not None for _ in range(rest[t]))
    if sizes and len(sizes) > MOST * total:
        return "number", sizes[len(sizes) // 2]
    if total and sum(n for t, n in rest.items() if _as_date(t)) > MOST * total:
        return "date", None
    return "text", {t.casefold() for t in rest}


def _renames(s: _Sheet) -> None:
    """A column is gone, and a new one looks like it. Never taken for the same without an answer."""
    for name in s.found:                                # answered before: also when the files before are gone
        old = s.answers.get(f"rename:{name}", KEEP)
        if old != KEEP and old in s.names:
            s.ask(Question("renamed", name, f"`{name}` is the old `{old}`.", (Choice(old, f"Yes, it is `{old}`"),), len(s.table)))
    gone = [c for c in s.known.columns if c["name"] not in s.names]
    new = [n for n in s.names if n in s.found and n not in s.usual and f"rename:{n}" not in s.answers and len(n) <= 180]
    if not gone or not new or not s.usual:
        return
    shapes = {n: _shape(s, s.names.index(n)) for n in new}
    for n in new:
        kind, what = shapes[n]
        fits = []
        for c in gone:
            if kind != c["kind"] or len(c["name"]) > 300:
                continue
            values = {v.casefold() for v in c.get("values") or ()}
            if kind == "date" or kind == "number" and c.get("median") and what and 1 / 3 <= what / c["median"] <= 3 or kind == "text" and values and len(values & what) >= 0.5 * len(what):
                fits.append(c["name"])
        if fits:
            s.ask(Question("renamed", n, f"{' and '.join(f'`{f}`' for f in fits)} {'is' if len(fits) == 1 else 'are'} not in this file, and `{n}` is new and looks alike.", tuple(Choice(f, f"It is the old `{f}`") for f in fits), len(s.table)))


def copies(cells: list, rows=None) -> tuple:
    """The rows whose text is the one of an earlier row, cell by cell. `rows`: only among these."""
    import pandas as pd
    at = np.arange(len(cells[0]) if cells else 0) if rows is None else np.array(rows, dtype=np.int64)
    if len(at) < 2:
        return ()
    codes = pd.DataFrame({j: pd.factorize(c[at], use_na_sentinel=False)[0] for j, c in enumerate(cells)})
    return tuple(at[codes.duplicated().to_numpy()].tolist())


def _copies(s: _Sheet) -> None:
    if rows := copies(s.table.cells):
        words = f"{len(rows):,} row{'s are' if len(rows) > 1 else ' is'} an exact copy of another one. They can be real: two equal sales."
        if s.ask(Question("exact_copies", "", words, (Choice("drop", "Keep only the first of each"),), len(rows), rows)) == "drop":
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


class _Read(dict):
    """{text: how it reads as a number}. A text that is not there is no number."""

    def __missing__(self, text: str) -> None:
        return None


def _decimal_comma(texts, cells: dict) -> bool:
    some = list(texts)[:200]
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
    if native not in ("number", "date") and _yes_no(s, name, rest):               # before the numbers: 1 and 0 can be among them
        return
    total = sum(rest.values())
    numbers = {t for t in rest if s.cells[j][t] is not None}
    n_numbers = sum(rest[t] for t in numbers)
    dates = {t for t in rest if t not in numbers and _as_date(t)}
    n_dates = sum(rest[t] for t in dates)
    if rest and native != "date" and n_numbers > MOST * total:
        if _numbers(s, j, name, rest, numbers, tokens, dashes, native):
            if any(o.name == "keep_text" and o.columns == (name,) for o in s.ops):          # it stays text, so nothing else looks at a N/A in it
                _no_values(s, name, rest, [*tokens, *dashes])
            return
    elif rest and n_dates > MOST * total:
        if _dates(s, name, rest, dates, tokens, dashes):
            return
    _text(s, name, rest + Counter({t: counts[t] for t in dashes}), [*tokens, *dashes])


def _blank_tokens(s: _Sheet, name: str, tokens: list) -> None:
    """In a column of numbers or dates N/A can only mean that there is none."""
    if tokens:
        s.ops.append(Op("set_blank", (name,), {"tokens": tokens}))


def _numbers(s: _Sheet, j: int, name: str, rest: Counter, numbers: set, tokens: list, dashes: list, native) -> bool:
    """True when the column is settled: read, or waiting for an answer."""
    total = sum(rest.values())
    if native != "number" and (why := number_text.looks_like_codes(numbers)):
        s.ops.append(Op("keep_text", (name,)))
        s.say("codes", name, total, f"`{name}` holds codes and not quantities ({why}), so it stays text.")
        return True
    read = number_text.read_column(Counter({t: rest[t] for t in numbers}), (s.comma[j] or s.usual.get(name, {}).get("decimal") == ",") and native != "number", s.cells[j])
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
    unsure = {t for t, c in cells.items() if not c.percent and c.value(decimal)} if in_percent else percents if percents else set()
    n_unsure = sum(rest[t] for t in unsure | unread)
    lost = total - sum(rest[t] for t in cells)          # what no reading explains
    use_percent = in_percent
    if n_unsure:
        what = "percentages and plain numbers" if unsure else "both decimal signs"
        options = (Choice("read", "They are percentages too: 0.15 means 0.15%" if in_percent else "Read 5% as 5"), Choice("blank", "Leave those cells blank"))[not unsure:]
        q = Question("percent_or_number" if unsure else "number_reading", name, f"`{name}` has {what}: {n_unsure:,} value{'s' if n_unsure > 1 else ''} can be read in two ways.", options, n_unsure, s.rows(name, unsure | unread), ("percent", "plain among percentages" if in_percent else "percentages among plain") if unsure else ("sign",))
        answer = s.ask(q)
        if n_unsure > 0.2 * total and answer == "":
            return True
        if answer == KEEP and n_unsure > UNREAD_SHARE * total:
            s.ops.append(Op("keep_text", (name,)))
            return True
        if answer == "read":
            unsure, use_percent = set(), True
    plain = {t for t, c in cells.items() if not c.currency and c.value(decimal)} if coins else set()          # the amount next to a zero is no matter
    if plain and 2 * named[""] <= total:
        n = sum(rest[t] for t in plain)
        q = Question("no_currency", name, f"{n:,} number{'s' if n > 1 else ''} in `{name}` {'have' if n > 1 else 'has'} no currency beside {'them' if n > 1 else 'it'}, the others have {coins[0]}.", (Choice("same", f"They are {coins[0]} too" if n > 1 else f"It is {coins[0]} too"), Choice("blank", "Leave those cells blank")), n, s.rows(name, plain), (coins[0],))
        answer = s.ask(q)
        if answer == "" and n > 0.2 * total:
            return True
        if answer == KEEP:
            if n > UNREAD_SHARE * total:
                s.ops.append(Op("keep_text", (name,)))
                return True
        if answer != "same":
            unread |= plain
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
    stands = sorted(t for t in cells if _stands_out(t, cells, rest, decimal))
    if stands:
        n = sum(rest[t] for t in stands)
        q = Question("placeholder_number", name, f"{n:,} cell{'s' if n > 1 else ''} of `{name}` hold{'' if n > 1 else 's'} {' or '.join(stands)}, which often stands for “missing”.", (Choice("blank", "It means missing"),), n, s.rows(name, set(stands)), tuple(stands))
        if s.ask(q) == "blank":
            tokens = [*tokens, *stands]
    _blank_tokens(s, name, tokens)
    s.ops.append(Op("parse_number", (name,), params))
    if read.note == "thousands":
        s.say("thousands", name, total, f"1,200 in `{name}` was read as twelve hundred.")
    if read.note == "decimals" and native != "number":
        s.say("thousands", name, total, f"1.200 in `{name}` was read as one and a fifth.")
    return True


def _nines(value: float) -> bool:
    """999, 99999, 999999.99, -99: whatever way it is written."""
    whole = f"{abs(value):.2f}".removesuffix(".00").removesuffix(".99")
    return set(whole) == {"9"} and len(whole) >= (2 if value < 0 else 3)


def _stands_out(token: str, cells: dict, rest: Counter, decimal: str) -> bool:
    """999 among ages. Among incomes from 1,000 to 90,000 it is a number like the others. -999 and 999999 are asked about wherever they are."""
    value = float(cells[token].value(decimal))
    if not _nines(value) or value in ALWAYS:
        return value in ALWAYS
    others = [v for c in cells.values() if not _nines(v := float(c.value(decimal)))]
    if not others:
        return False
    most = max(map(abs, others))
    return abs(value) > 3 * most and (rest[token] > 1 or abs(value) > 10 * most) or value < 0 and min(others) >= 0 and len(others) > 1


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
        order = answer or "none"                          # while it waits, none of them is read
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
    impossible = sum(rest[t] for t in dates if clean_apply.date(t, params) is None and t not in numbers and t not in months and t not in (parts if first and second and order == "none" else both))
    agreed = sum(rest[t] for t, m in parts.items() if int(m[1 if order == "month" else 2]) > 12) if first and second and order != "none" else 0
    lost += impossible
    if lost - agreed > UNREAD_SHARE * total:
        if s.ask(Question("unread_text", name, f"{lost:,} of {total:,} texts in `{name}` are not dates. Read as dates, they are blank with their text beside them.", (Choice("read", "Read the others as dates"),), lost, s.rows(name, set(rest) - dates))) != "read":
            return True
    elif lost:
        s.say("unread_text", name, lost, f"{lost:,} text{'s' if lost > 1 else ''} in `{name}` {'are' if lost > 1 else 'is'} not a date: blank, with the text beside it.")
    more = sum(rest[t] for t in dates if clean_apply.more_than_a_date(t) and clean_apply.date(t, params) is not None)
    if more:
        s.say("offset", name, more, f"{more:,} time{'s' if more > 1 else ''} in `{name}` {'are' if more > 1 else 'is'} the local time as written. What the text says about the time zone stays beside {'them' if more > 1 else 'it'}.")
    read = {t: d for t in dates if (d := clean_apply.date(t, params)) is not None} if any(_BEGINS.search(t) for t in dates) else {}
    begins = {t for t, d in read.items() if (d.year, d.month, d.day) in NO_DAY and d == d.normalize()}
    others = {d.year for t, d in read.items() if t not in begins}
    stands = sorted(t for t in begins if others and min(abs(read[t].year - y) for y in others) > FAR)
    if stands:
        n = sum(rest[t] for t in stands)
        q = Question("placeholder_text", name, f"{n:,} date{'s' if n > 1 else ''} in `{name}` {'are' if n > 1 else 'is'} a day such as 1900-01-01, far from all others. Many programs write it for “missing”.", (Choice("blank", "It means missing"),), n, s.rows(name, set(stands)), tuple(stands))
        if s.ask(q) == "blank":
            tokens = [*tokens, *stands]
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


def _like_known(s: _Sheet, name: str, rest: Counter, forms: dict) -> dict:
    """A value that is new in this regular table and nearly the same as a known one: Bengalooru and Bengaluru."""
    known = {v.casefold(): v for v in (s.usual.get(name) or {}).get("values") or ()}
    thought = {a: forms.get(b, b) for c, a, b in s.known.pairs if c == name and a in rest and b in rest}
    told = f"like:{name}:"
    asked = {q[len(told):]: v for q, v in s.answers.items() if q.startswith(told) and v != KEEP}
    out = {}
    for t in sorted(rest):
        if t in forms or t in known.values():
            continue
        near = asked.get(t) or known.get(t.casefold()) or next((v for k, v in sorted(known.items()) if _near(t.casefold(), k)), None)
        by_ai = near is None and t in thought
        near = near or thought.get(t)
        if near and len(told) + len(t) <= 190 and len(near) <= 300:
            words, same = (f"The AI thinks that two values of `{name}` mean the same. Nobody checked that.", f"It is the same as “{near}”") if by_ai else (f"A value of `{name}` is new and nearly the same as one of the files before.", "It is the same: write it as before")
            q = Question("spelling", name, words, (Choice(near, same),), rest[t], s.rows(name, {t}), ("like", t))
            if s.ask(q) not in ("", KEEP):
                out[t] = near
    return out


def _near(a: str, b: str) -> bool:
    """One letter apart, or two in a long word. Never when a digit is in it: A-1001 and A-1002 are two things."""
    if a == b or min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 2 or any(c.isdigit() for c in a + b):
        return False
    most = 2 if min(len(a), len(b)) >= 8 else 1
    size = len(a) // (most + 1)
    if not any(a[k * size:(k + 1) * size] in b for k in range(most + 1)):            # so few changes leave one of the parts whole. Nearly all pairs end here
        return False
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
        if min(row) > most:
            return False
    return row[-1] <= most


def _says(text: str) -> bool | None:
    """Yes, no, or neither."""
    if len(text) > 12:
        return None
    t = unicodedata.normalize("NFC", text).lower()
    return _WORDS.get({"1.0": "1", "0.0": "0"}.get(t, t.removesuffix(".")))


def _yes_no(s: _Sheet, name: str, rest: Counter) -> bool:
    seen = {t.lower() for t in rest}
    if seen == {"true", "false"} or seen in ({"true"}, {"false"}):
        s.ops.append(Op("parse_bool", (name,), {"yes": [t for t in rest if t.lower() == "true"] or ["true"], "no": [t for t in rest if t.lower() == "false"] or ["false"]}))
        return True
    said = {t: v for t in rest if (v := _says(t)) is not None}
    ways, others = {t.lower() for t in said}, sum(n for t, n in rest.items() if t not in said)
    one_way = any(ways <= set(pair) for pair in PAIRS) or ways <= {"1", "0", "1.0", "0.0"}
    if set(said.values()) != {True, False} or one_way or others > UNREAD_SHARE * sum(rest.values()):
        return False
    more = f" {others:,} other value{'s' if others > 1 else ''} would be blank, with the text beside {'them' if others > 1 else 'it'}." if others else ""
    q = Question("yes_no", name, f"`{name}` says yes and no in {len(ways)} ways.{more}", (Choice("read", "Read them as yes and no"),), sum(rest.values()), s.rows(name, set(rest)))
    answer = s.ask(q)
    if answer != "read":                                # waiting or kept: there is no second question about the same words
        return True
    s.ops.append(Op("parse_bool", (name,), {"yes": [t for t in said if said[t]], "no": [t for t in said if not said[t]]}))
    return True


_WIDE = {c + 0xFEE0: c for c in range(0x21, 0x7F)}         # letters of full width
_UNSEEN = dict.fromkeys(map(ord, "\u200b\u2060\ufeff\u00ad\u200e\u200f"))          # not the joiners, which change a word in Hindi and Persian
_QUOTES = "'\"`\u2018\u2019\u201c\u201d"
_BETWEEN = re.compile(r"(?<=[^\W\d_])(?:\s*[&/]\s*|\s+and\s+|[\s_\-\u2010-\u2014]+)(?=[^\W\d_])")
LETTERS = 5                     # with fewer, a hyphen or a slash can be all that tells two values apart: X-S and XS, M/F and MF


def _plain_word(text: str) -> str:
    """Without capital letters, more than one space, and a full stop at the end. Accents stay. lower() and not casefold(), which makes one word of Maße and Masse."""
    words = " ".join(text.split())
    if len(words) > 3 and words[-1] == "." and words[-2].isalpha():             # Completed. and Completed. Not C. and C, and not A+
        words = words[:-1]
    return words.casefold() if words.isascii() else words.lower()


def _same_word(text: str) -> str:
    """The same for two texts that may be one word. It only decides what a person is asked. Digits keep every sign: A-1001 and A1001, 10-20 and 1020 are two things."""
    words = " ".join(unicodedata.normalize("NFC", text).translate(_WIDE).translate(_UNSEEN).split())
    if len(words) > 3 and words[0] in _QUOTES and (words[1:].strip(_QUOTES) or " ")[0].isalpha():
        words = words.strip(_QUOTES).strip()
    if len(words) > 3 and words[-1] in ",;:!" and words[-2].isalpha():
        words = words[:-1]
    words = _plain_word(words)
    if any(c.isnumeric() for c in words) or sum(c.isalpha() for c in words) < LETTERS:
        return words
    return _BETWEEN.sub("", words)


def _slips(s: _Sheet, name: str, groups: dict, forms: dict) -> dict:
    """A rare word one slip of the hand away from a frequent one: Stationrey beside Stationery. It can be another word, so it is only asked about."""
    if _of_people(name, groups):
        return {}
    told = {q.detail[1] for q in (*s.questions, *s.answered) if q.column == name and q.rule == "spelling" and q.detail[:1] == ("like",)}
    size = {k: sum(seen.values()) for k, seen in groups.items()}
    often = defaultdict(list)                           # by the first letter, which is hardly ever the wrong one: Billed and Filled are two words
    for k in sorted(size, key=lambda k: (-size[k], k))[:200]:
        if size[k] >= OFTEN:
            often[k[:1]].append(k)
    found = []
    for k, seen in groups.items():
        text = next(iter(seen))
        if len(seen) == 1 and text not in told and text not in forms and (near := next((o for o in often[k[:1]] if RARER * size[k] <= size[o] and _slip(k, o)), None)):
            best = max(sorted(groups[near]), key=lambda x: (groups[near][x], x))
            found.append(({text: forms.get(best, best)}, size[k]))
    found.sort(key=lambda p: (-p[1], sorted(p[0])))
    if len(found) > MOST_WORDS:
        more = found[MOST_WORDS:]
        found = [*found[:MOST_WORDS], ({t: b for p, _ in more for t, b in p.items()}, sum(n for _, n in more))]
    out = {}
    for joined, n in found:
        many = len(joined) > 1
        q = Question("spelling", name, f"{len(joined):,} rare value{'s' if many else ''} of `{name}` {'are' if many else 'is'} one letter away from a frequent one. It can be a slip, or another word.",
                     (Choice("join", "It is a slip: write it as the frequent one"),), n, s.rows(name, set(joined)), tuple(sorted(joined.items())))
        if s.ask(q) == "join":
            out |= joined
    return out


_FULL_NAME = re.compile(r"(?!.* (?:and|of) )[^\W\d_]+(?:['’-][^\W\d_]+)*(?: [^\W\d_]\.?)?(?: [^\W\d_]+(?:['’-][^\W\d_]+)*){1,2}")


def _of_people(name: str, groups: dict) -> bool:
    """Ben Carter and Ben Cartek are two people. By the name of the column, or because nearly all its values look like full names and its name does not say that it holds things."""
    if pii_redaction.withheld_columns([name]):
        return True
    texts = [next(iter(seen)) for seen in groups.values()]
    return not pii_redaction.names_a_thing(name) and sum(bool(_FULL_NAME.fullmatch(t)) for t in texts) >= 0.8 * len(texts)


OFTEN, RARER = 10, 5           # so many times, and so many times as often as the rare one


def _slip(a: str, b: str) -> bool:
    """One letter lost, added, wrong, or exchanged with the next one. Not a letter more at the end (Shirt, Shirts), nor an accent."""
    if a == b or min(len(a), len(b)) < LETTERS or abs(len(a) - len(b)) > 1 or a.startswith(b) or b.startswith(a) or not (a + b).isascii() or not (a + b).replace(" ", "").isalpha():
        return False
    i = next(i for i, (x, y) in enumerate(zip(a, b)) if x != y)
    return (a[i + 1:] == b[i + 1:] or a[i:] == b[i + 1:] or a[i + 1:] == b[i:] or a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:])


def _says_nothing(text: str) -> bool:
    """Unknown, (blank), N.A., <null>, ???: the whole cell."""
    if len(text) > 30:
        return False
    if _ONLY_SIGNS.fullmatch(text):
        return True
    t = " ".join(text.casefold().split())
    if len(t) > 2 and t[0] + t[-1] in ("()", "[]", "<>", "{}"):
        t = t[1:-1].strip()
        if t in MISSING:
            return True
    return t.removesuffix(".") in NO_VALUE or t in ("n.a.", "n.a", "n. a.", "n/a.", "k.a.", "k. a.")


def _no_values(s: _Sheet, name: str, rest: Counter, tokens: list) -> Counter:
    """What may stand for “missing” in a column that stays text. It gives back the values that are left. `tokens`: N/A, and only a dash."""
    out: list = []
    if tokens and rest:
        n = sum(s.counts[s.names.index(name)][t] for t in tokens)
        q = Question("placeholder_text", name, f"{n:,} cell{'s' if n > 1 else ''} of `{name}` hold{'' if n > 1 else 's'} {'a word such as N/A' if any(t not in DASHES for t in tokens) else 'only a dash'}, which can mean missing or be a value.", (Choice("blank", "It means missing"),), n, s.rows(name, set(tokens)), tuple(sorted(tokens)))
        if s.ask(q) == "blank":
            out += tokens
    words = [t for t in rest if t not in DASHES and _says_nothing(t)]
    if words and len(words) < len(rest):                # another question than the one about N/A: “unknown” is more often a value
        n = sum(rest[t] for t in words)
        q = Question("placeholder_text", name, f"{n:,} cell{'s' if n > 1 else ''} of `{name}` hold{'' if n > 1 else 's'} a word such as “unknown” or a sign such as “?”, which can mean missing or be a value.", (Choice("blank", "It means missing"),), n, s.rows(name, set(words)), tuple(sorted(words)))
        answer = s.ask(q)
        if answer == "blank":
            out += words
        if answer != KEEP:
            rest = Counter({t: n for t, n in rest.items() if t not in words})
    if out:
        s.ops.append(Op("set_blank", (name,), {"tokens": out}))
    return rest


def _text(s: _Sheet, name: str, rest: Counter, tokens: list) -> None:
    """A column that stays text. Nothing in it is changed without an answer."""
    rest = _no_values(s, name, rest, tokens)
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
        groups[_same_word(t)][t] += n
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
            how = "capital letters, spaces or a full stop" if all(_plain_word(t) == _plain_word(b) for t, b in joined.items()) else "capital letters, spaces, or signs such as a hyphen or “&”"
            q = Question("spelling", name, f"{words:,} value{'s' if words > 1 else ''} of `{name}` differ{'' if words > 1 else 's'} from another one only in {how}.",
                         (Choice("join", "Write them the same way"),), n, s.rows(name, set(joined)), tuple(sorted(joined.items())))
            if s.ask(q) == "join":
                earlier = {b for a in s.known.answers if (a["rule"], a["column"], a["choice"]) == ("spelling", name, "join") and _same(q, a["detail"]) for _, b in a["detail"]}
                words = defaultdict(set)                # the last question is about many words: each stays a word of its own
                for t, b in joined.items():
                    words[b] |= {t, b}
                as_before = {b: next((t for t in sorted(every) if t in earlier), b) for b, every in words.items()}         # also when the other way is more frequent here
                joined = {t: as_before[b] for b, every in words.items() for t in every if t != as_before[b]}
                forms = {**{t: joined.get(best, best) for t, best in forms.items()}, **joined}
        forms |= _like_known(s, name, rest, forms)
        forms |= _slips(s, name, groups, forms)
    if forms:
        s.ops.append(Op("map_values", (name,), {"mapping": forms}))
