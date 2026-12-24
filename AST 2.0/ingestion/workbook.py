"""
workbook.py - looks into an .xlsx file before anything opens it.

    look(data, most) -> Look      how large its sheets really are, and the cells whose value is not in the file

A workbook is a compressed folder of XML. One value in the last cell of a sheet (XFD1048576) makes a file of 5 KB that a reader turns into 17 thousand
million cells, which takes all the memory of the computer. So the places of the filled cells are read first, as a stream, without keeping any of them.

Two things that a reader gives as an empty cell are not empty: an error such as #DIV/0!, and a formula that no program has worked out yet.
Anything that is not such a folder (the old .xls) gives an empty Look: the reader decides. Standard library only.
"""
from __future__ import annotations

import io
import posixpath
import re
import zipfile
from typing import NamedTuple
from xml.etree import ElementTree

MOST_CELLS = 5_000_000              # of a sheet, from its first cell to its last one
MOST_KEPT = 100_000                 # places of errors and formulas
_PLACE = re.compile(r"([A-Z]{1,3})([0-9]{1,7})")
_FILLED = re.compile(rb'<c r="([A-Z]{1,3})([0-9]{1,7})"[^>]*><(?:v>[^<]|f|is)')
_ERROR = re.compile(rb'<c r="([A-Z]{1,3})([0-9]{1,7})"[^>]*\bt="e"[^>]*>(?:<f[^>]*/>|<f[^>]*>[^<]*</f>)?<v>([^<]*)</v>')
_HEAD = re.compile(rb'<c r="([A-Z]{1,3})([0-9]{1,7})"[^>]*>')
_NO_RESULT = re.compile(rb"(?:<f[^>]*/>|</f>)(?:<v/>|<v></v>|</c>)")
_LONGEST_ROW = 64 << 20
_CHUNK = 1 << 22


MOST_UNPACKED = 2 * 1024 ** 3        # bytes: a file of 2 MB can unpack to 2 GB


class TooLarge(ValueError):
    """str(e) is written for the user."""


class Sheet(NamedTuple):
    rows: int                       # up to the last filled one
    columns: int
    errors: dict                    # {(row, column): "#DIV/0!"}, from 1
    formulas: list                  # [(row, column)] without a result


class Look(NamedTuple):
    sheets: dict                    # {name: Sheet}


def _column(letters: str) -> int:
    n = 0
    for c in letters:
        n = n * 26 + ord(c) - 64
    return n


def reason(exc: Exception, otherwise: str) -> str:
    """What a person is told about a file that was not read. Only the sentence of TooLarge is ours: any other error may hold text of the file."""
    return str(exc) if isinstance(exc, TooLarge) else otherwise


class _Unusual(Exception):
    """The sheet is not written in the way that every program writes it."""


class _Sheet:
    """What was found so far."""

    def __init__(self, most: int):
        self.most = most
        self.rows = self.columns = 0
        self.errors, self.formulas = {}, []

    def reaches(self, rows: int, columns: int) -> None:
        self.rows, self.columns = max(self.rows, rows), max(self.columns, columns)
        if self.rows * self.columns > self.most:
            raise TooLarge(f"A sheet of this workbook has over {self.most // 1_000_000} million cells from its first to its last one. Save the sheet as a CSV file and add that one.")

    def odd(self, row: int, column: int, error: str = "") -> None:
        self.reaches(row, column)
        if error:
            self.errors[row, column] = error
        else:
            self.formulas.append((row, column))
        if len(self.errors) + len(self.formulas) > MOST_KEPT:
            raise TooLarge("This workbook has more than 100,000 cells with an error or without a result. Open it, let it work out its formulas, and save it again.")

    def done(self) -> Sheet:
        return Sheet(self.rows, self.columns, self.errors, self.formulas)


def _usual(pieces, most: int) -> Sheet:
    """A sheet whose cells all begin with <c r="A1": every program writes them so. The work is done by a few patterns over a whole piece."""
    found, rest = _Sheet(most), b""
    for piece in pieces:
        text = rest + piece
        cut = text.rfind(b"</row>") + 6
        if cut == 5:
            if len(text) > _LONGEST_ROW:
                raise _Unusual()
            rest = text
            continue
        text, rest = text[:cut], text[cut:]
        if text.count(b"<c") != text.count(b'<c r="') + text.count(b"<col") + text.count(b"<conditional"):
            raise _Unusual()
        filled = _FILLED.findall(text)
        if filled:
            found.reaches(max(map(int, {n for _, n in filled})), max(map(_column, {c.decode() for c, _ in filled})))
        for m in _ERROR.finditer(text) if b't="e"' in text else ():
            found.odd(int(m[2]), _column(m[1].decode()), m[3].decode("utf-8", "replace").strip()[:20])
        for m in _NO_RESULT.finditer(text) if b"<f" in text else ():
            head = _HEAD.match(text, text.rfind(b"<c ", 0, m.start()))
            if head and b't="str"' not in head[0] and b't="e"' not in head[0]:
                found.odd(int(head[2]), _column(head[1].decode()))
    if b"<c" in rest:
        raise _Unusual()
    return found.done()


def _any(stream, most: int) -> Sheet:
    """Every other way that is allowed, ten times as slow: cells without a place, other prefixes, other quotes."""
    found, row, at, cell, kind, formula, value = _Sheet(most), 0, 0, None, "", False, ""
    for event, tag in ElementTree.iterparse(stream, events=("start", "end")):
        name = tag.tag.rpartition("}")[2]
        if event == "start":
            if name == "row":
                row, at = int(tag.get("r", row + 1)), 0
            elif name == "c":
                m = _PLACE.fullmatch(tag.get("r", ""))
                at, row = (_column(m[1]), int(m[2])) if m else (at + 1, row)
                kind, formula, value = tag.get("t", ""), False, ""
            continue
        if name == "f":
            formula = True
        elif name in ("v", "t"):
            value += (tag.text or "")[:20]
        elif name == "c":
            if value and kind == "e":
                found.odd(row, at, value.strip())
            elif value:
                found.reaches(row, at)
            elif formula and kind != "str":                 # with t="str" the result is an empty text
                found.odd(row, at)
        if name in ("c", "row"):
            tag.clear()
    return found.done()


def _parts(book: zipfile.ZipFile) -> dict:
    """{name of the sheet: its file in the folder}"""
    of = {}
    for r in ElementTree.fromstring(book.read("xl/_rels/workbook.xml.rels")):
        of[r.get("Id")] = posixpath.normpath(r.get("Target", "").lstrip("/") if r.get("Target", "").startswith("/") else posixpath.join("xl", r.get("Target", "")))
    out = {}
    for tag in ElementTree.fromstring(book.read("xl/workbook.xml")).iter():
        if tag.tag.rpartition("}")[2] == "sheet":
            ref = next((v for k, v in tag.attrib.items() if k.rpartition("}")[2] == "id"), None)
            if of.get(ref) in book.namelist():
                out[tag.get("name")] = of[ref]
    return out


def look(data: bytes, most: int = MOST_CELLS) -> Look:
    """TooLarge for a sheet that must not be opened: more than `most` cells."""
    if data[:2] != b"PK":
        return Look({})
    found = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as book:
            if sum(i.file_size for i in book.infolist()) > MOST_UNPACKED:
                raise TooLarge("This workbook is far larger inside than its size says. Save the sheet as a CSV file and add that one.")
            for name, part in _parts(book).items():
                try:
                    with book.open(part) as fh:
                        found[name] = _usual(iter(lambda: fh.read(_CHUNK), b""), most)
                except _Unusual:
                    with book.open(part) as fh:
                        found[name] = _any(fh, most)
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, ValueError, RuntimeError, OSError) as e:
        if isinstance(e, TooLarge):
            raise
        return Look({})                                     # whatever it is, the reader says it in its own words
    return Look(found)
