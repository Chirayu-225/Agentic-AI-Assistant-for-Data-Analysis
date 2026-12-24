"""
text_table.py - a file as a table of text, before anything guesses a type (section 4 of docs/design/cleaning-engine.md, "Read").

    read(data, filename, layout=None) -> TextTable, or Unreadable

Every cell is the text of the file, a blank is "". A cell of Excel that holds a date is its ISO text, and a number its shortest text; `native`
says which columns are numbers or dates in the workbook itself, so that 1.234 there is never taken for 1,234.
Every row knows its line in the file. A line that is not data is in `aside` with its reason, so that rows + aside + blank lines + header = all lines.

`layout` is the operation use_layout. Without one it is found here, and TextTable.layout is what was found: the same operation gives the same
table again. TextTable.asks holds what could not be decided (two sheets, two possible headers).
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import math
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Optional

import numpy as np

from data_cleaning import clean_read
from data_cleaning.clean_ops import Op, cell_text
from ingestion import workbook

EXTRA = "extra_value"
MOST_UNNAMED = 50
MOST_CELLS = 5_000_000          # of a workbook, which is compressed: its size in MB says little
EXCEL = (".xlsx", ".xlsm", ".xls", ".xlsb", ".ods")


class Unreadable(ValueError):
    """str(e) is written for the user."""


@dataclass(frozen=True, eq=False)
class TextTable:
    names: list                 # as the file has them
    cells: list                 # one array of texts for each column
    lines: np.ndarray           # the line in the file of every row
    aside: list                 # [(line, reason, whether it adds up or None)]
    blank: list                 # empty lines
    layout: Op
    asks: list                  # [{"kind", "candidates"}]
    flags: list                 # [(line, reason)] rows that stay and may not be data
    native: dict                # {column number: "number" | "date" | "yes_no"}
    sheets: list                # names of the sheets that hold a table
    records: int                # lines of the file with something in them, and without
    encoding: str
    renamed: bool               # two columns had the same name in the file
    usual_sheet: str = ""       # the one that is used until somebody chooses
    place: str = ""             # "" for the layout that is found here. Otherwise which other one somebody chose: an answer about one sheet says nothing about another
    day: object = None          # when it was uploaded, as far as that is known: the “today” of the checks

    def __len__(self) -> int:
        return len(self.lines)

    @property
    def sheet_place(self) -> str:
        """The same for the sheet alone: the question about the line of the names is one of each sheet."""
        sheet = self.layout.params["sheet"]
        return "" if sheet == self.usual_sheet else of_sheet(sheet)


def read(data: bytes, filename: str, layout: Optional[Op] = None, sheet: str = "") -> TextTable:
    """`sheet`: the one that somebody chose. The rest of the layout is found in it."""
    if filename.lower().endswith(EXCEL):
        return _excel(data, layout, sheet)
    return _delimited(data, layout)


def of_sheet(name: str) -> str:
    return hashlib.sha256(repr(name).encode()).hexdigest()[:8]


def placed(table: TextTable, usual_header: int) -> str:
    """The name of this layout for the questions about it."""
    p = table.layout.params
    if p["header"] == usual_header:
        return table.sheet_place
    return hashlib.sha256(repr((p["sheet"], p["header"])).encode()).hexdigest()[:8]


def _with_names(read_it, how) -> dict:
    """When no line looks like names, the first one is used until somebody says that the file has none: that is what files are like."""
    res = read_it(how)
    lines = [c["line"] for a in res.get("asks", ()) if a["kind"] == "headerless" for c in a["candidates"]]
    if how.header is None and res["status"] == "ok" and lines:
        named = read_it(how._replace(header=lines[0]))
        if named["status"] == "ok" and named["rows"]:
            return {**named, "asks": res["asks"]}
    return res


# ── text files ───────────────────────────────────────────────────────────────

def _delimited(data: bytes, layout: Optional[Op]) -> TextTable:
    p = layout.params if layout else {}
    try:
        res = _with_names(lambda how: clean_read.read(data, how), clean_read.Layout(p.get("header"), p.get("delimiter", ""), p.get("encoding", "")))
    except LookupError:
        raise Unreadable("The file has an encoding that is not known here.") from None
    if res["status"] != "ok":
        raise Unreadable(f"The file could not be read as a table: {res['reason']}.")
    st = res["structure"]
    records = len(res["rows"]) + len(res["excluded"]) + len(res["blanks"])
    return _table(res, {}, [], "", st["delimiter"]["value"], st["encoding"]["value"], records, lambda x: next(csv.reader([x["raw"]], delimiter=st["delimiter"]["value"]), []),
                  lambda line, kept={}: (kept or kept.update(_records(data, st["encoding"]["value"], st["delimiter"]["value"])) or kept)[line])


# ── workbooks ────────────────────────────────────────────────────────────────

def _cell(v) -> str:
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return cell_text(v) if not isinstance(v, dt.time) else v.isoformat()
    if isinstance(v, dt.timedelta):
        return str(v)
    if isinstance(v, float) and math.isfinite(v):           # 0.00001 and not 1e-05, which looks like a code
        text = format(Decimal(repr(v)), "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return v if isinstance(v, str) else cell_text(v)


def _kind(v) -> str:
    if isinstance(v, bool):
        return "yes_no"
    if isinstance(v, (int, float)):
        return "number"
    return "date" if isinstance(v, (dt.datetime, dt.date)) else "text"


def _excel(data: bytes, layout: Optional[Op], chosen: str) -> TextTable:
    try:
        seen = workbook.look(data, MOST_CELLS).sheets
        if sum(s.rows * s.columns for s in seen.values()) > MOST_CELLS:
            raise Unreadable(f"This workbook has over {MOST_CELLS // 1_000_000} million cells. Save the sheet as a CSV file and add that one.")
        from python_calamine import CalamineWorkbook
        book = CalamineWorkbook.from_filelike(io.BytesIO(data))
        found = {}
        sheets_there = [(name, book.get_sheet_by_name(name)) for name in book.sheet_names]
        if sum(s.height * s.width for _, s in sheets_there) > MOST_CELLS:
            raise Unreadable(f"This workbook has over {MOST_CELLS // 1_000_000} million cells. Save the sheet as a CSV file and add that one.")
        for name, sheet_there in sheets_there:
            rows = sheet_there.to_python(skip_empty_area=False)
            filled = sum(1 for r in rows if sum(v != "" and v is not None for v in r) >= 2)
            found[name] = (rows, filled)
    except Unreadable:
        raise
    except workbook.TooLarge as e:
        raise Unreadable(str(e)) from None
    except Exception as e:  # noqa: BLE001 - whatever the workbook does, the user gets a sentence
        raise Unreadable(f"The workbook could not be opened ({type(e).__name__}).") from None
    with_table = [n for n, (_, filled) in found.items() if filled >= 2]
    p = layout.params if layout else {}
    usual = max(with_table, key=lambda n: found[n][1]) if with_table else ""
    sheet = p.get("sheet") or chosen or usual
    if sheet not in found:
        raise Unreadable(f"There is no sheet “{sheet}” in the workbook." if sheet else "No sheet of the workbook holds a table.")
    rows = found[sheet][0]
    records = [(i, [_cell(v) for v in r]) for i, r in enumerate(rows, 1)]
    hidden = seen.get(sheet) or workbook.Sheet(0, 0, {}, [])
    for (r, c), text in hidden.errors.items():              # the reader gives an empty cell for #DIV/0!
        if r <= len(records) and c <= len(records[r - 1][1]):
            records[r - 1][1][c - 1] = text
    res = _with_names(lambda how: clean_read.read_records(records, how), clean_read.Layout(p.get("header")))
    if res["status"] != "ok":
        raise Unreadable(f"The sheet could not be read as a table: {res['reason']}.")
    by_line, of_line = dict(enumerate(rows, 1)), dict(records)
    native = {}
    for j in range(len(res["columns"])):
        kinds = {_kind(v) for line, _ in res["rows"] if j < len(by_line[line]) and (v := by_line[line][j]) != "" and v is not None}
        if len(kinds) == 1 and kinds != {"text"}:
            native[j] = kinds.pop()
    if len(with_table) > 1 and not p.get("sheet"):
        res["asks"].append({"kind": "sheet", "candidates": [{"name": n, "rows": found[n][1]} for n in with_table]})
    if hidden.formulas:
        res["asks"].append({"kind": "formulas", "count": len(hidden.formulas), "candidates": []})
    return replace(_table(res, native, with_table, sheet, "", "", len(records), lambda x: of_line[x["line"]], of_line.__getitem__), usual_sheet=usual)


def _records(data: bytes, encoding: str, delimiter: str) -> dict:
    """{the line it starts on: every value of it}"""
    reader, out, before = csv.reader(io.StringIO(data.decode("utf-8-sig" if encoding == "utf-8" else encoding).replace("\r\n", "\n").replace("\r", "\n")), delimiter=delimiter), {}, 0
    for row in reader:
        out[before + 1] = row
        before = reader.line_num
    return out


def _like_the_others(fields: list, rows: list) -> bool:
    """Whether what this row holds looks like its column: one word where the others have one word."""
    for j, text in enumerate(fields):
        seen = [f[j].strip() for _, f in rows if f[j].strip()]
        if text.strip() and (not seen or len(text.split()) > max(len(t.split()) for t in seen) or len(text.strip()) > 1.5 * max(map(len, seen)) or text.rstrip().endswith(":")):
            return False
    return True


# ── both ─────────────────────────────────────────────────────────────────────

def _table(res: dict, native: dict, sheets: list, sheet: str, delimiter: str, encoding: str, records: int, fields, every) -> TextTable:
    from data_cleaning.stage0_bridge import _normal_classes, _only_extra
    names, rows, aside = [c["name"] for c in res["columns"]], list(res["rows"]), []
    width, extras = len(names), {}
    spare = [x for x in res["excluded"] if x["reason"] == "extra_field"]
    normal = _normal_classes(rows, width) if spare else []
    maybe = []
    for x in res["excluded"]:
        if x["reason"] == "footer_note" and len(f := fields(x)) == width and 2 * sum(1 for c in f if c.strip()) >= width:
            rows.append((x["line"], f))                 # with two columns, a row with one blank looks like a note
            if not _like_the_others(f, res["rows"]):
                maybe.append((x["line"], "note_or_record"))
        elif x["reason"] == "extra_field" and len(f := fields(x)) == width + 1 and _only_extra(f, normal):
            rows.append((x["line"], f[:width]))
            extras[x["line"]] = f[width]
        else:
            aside.append((x["line"], x["reason"], "does_not_add_up" not in x["tags"] if x["reason"] == "total_row" else None))
    if extras:
        name = EXTRA
        while name in names:
            name += "_"
        names = [*names, name]
        rows = [(line, [*f, extras.get(line, "")]) for line, f in rows]
    elif any(a["kind"] == "ragged_breaker" for a in res["asks"]):       # the values that have no name keep a column of their own
        whole = {line: every(line) for line, _ in rows}
        more = max((len(f) for f in whole.values() if any(c.strip() for c in f[width:])), default=width) - width
        if more > MOST_UNNAMED:
            raise Unreadable("The file could not be read as a table: many rows have far more values than there are names.")
        names = [*names, *(EXTRA if k == 0 else f"{EXTRA}_{k + 1}" for k in range(more))]
        rows = [(line, (whole[line] + [""] * len(names))[:len(names)]) for line, _ in rows]
    rows.sort(key=lambda r: r[0])
    cells = [np.array([f[j] for _, f in rows], dtype=object) for j in range(len(names))]
    header = res["structure"].get("header_line") or 0
    layout = Op("use_layout", (), {"sheet": sheet, "delimiter": delimiter, "encoding": encoding, "header": header})
    flags = [(f["line"], f["reason"]) for f in res["flags"] if f["reason"] in ("possible_shift", "note_or_record", "total_label_only")]
    flags = sorted([*flags, *maybe])
    return TextTable(names, cells, np.array([line for line, _ in rows], dtype=np.int64), aside, res["blanks"], layout, [a for a in res["asks"]], flags, native, sheets, records, encoding,
                     any(f["reason"] == "duplicate_header_cell" for f in res["flags"]))
