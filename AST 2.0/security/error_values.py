"""
error_values.py - an error message as the AI may see it when it is asked to correct its code.

    for_the_ai(error, code, tables)      the message without values from the data
    without_private(text, table)         a calculated result without the values of columns that somebody marked as private

An error often quotes the cell it failed on ("could not convert string to float: 'Asha Rao'"). The model needs to know what kind of
problem it was, not whose name it was. What the model wrote itself, and the names of columns, stay: they are not news to it.
  1. a quoted text stays only when it is in the code or is the name of a column
  2. what a parser could not read comes after a colon and without quotes: it is cut off
  3. any run of words that is exactly a value of a cell is taken out, wherever it stands
Then the masking of personal data runs over the rest.
"""
from __future__ import annotations

import re
from typing import Iterable

import pandas as pd

from security import pii_redaction, sending

VALUE = "[a value]"
_LONGEST = 1500                 # more of an error helps nobody
_WORDS = 8                      # the longest value that is looked for, in words
_QUOTED = re.compile(r"'((?:[^'\\\n]|\\.){1,400})'(?!\w)|\"((?:[^\"\\\n]|\\.){1,400})\"(?!\w)|`([^`\n]{1,400})`")
_AFTER = re.compile(r"((?:unable to parse|could not parse|cannot parse|unknown (?:datetime )?string format|invalid literal[^:\n]*|could not convert [^:\n]*|unconverted data remains[^:\n]*)\s*:\s*)([^\n]+)", re.I)
_WORD = re.compile(r"[^\s,;:()\[\]{}'\"`=]+")
_SHORT_NUMBER = re.compile(r"[-+]?[\d.]{1,4}")         # a position or a count, far more often than somebody's data


def for_the_ai(error, code: str = "", tables: Iterable[pd.DataFrame] = ()) -> str:
    text, code, tables = str(error or "")[:_LONGEST], str(code or ""), list(tables)
    columns = {str(c) for t in tables for c in t.columns}

    def known(part: str) -> bool:
        return not part.strip() or part in columns or part in code

    def quoted(m: re.Match) -> str:
        inside = next(g for g in m.groups() if g is not None)
        return m[0] if known(inside) else VALUE
    text = _QUOTED.sub(quoted, text)
    text = _AFTER.sub(lambda m: m[0] if m[2].strip().startswith(VALUE) or known(m[2].strip().strip("'\"")) else m[1] + VALUE, text)
    return pii_redaction.redact_pii(_without_cells(text, tables, known))[0]


def without_private(text: str, table: pd.DataFrame) -> str:
    held = sending.marked(table.columns)
    return _without_cells(str(text), [table[held]], lambda part: False) if held else str(text)


def _without_cells(text: str, tables: list[pd.DataFrame], known) -> str:
    words = list(_WORD.finditer(text))
    runs = {}
    for i in range(len(words)):
        for j in range(i, min(i + _WORDS, len(words))):
            part = text[words[i].start():words[j].end()]
            for shape in {part, part.rstrip(".")}:
                if len(shape) > 2 and not known(shape) and not _SHORT_NUMBER.fullmatch(shape):
                    runs.setdefault(shape.lower(), set()).add(shape)
    if not runs:
        return text
    found: set[str] = set()
    for table in tables:
        for at in range(table.shape[1]):
            column = table.iloc[:, at]
            if pd.api.types.is_bool_dtype(column):
                continue
            cells = column.dropna().astype(str).str.strip().str.lower()
            found |= set(cells[cells.isin(list(runs))].unique())
    for shape in sorted((s for f in found for s in runs[f]), key=len, reverse=True):
        text = re.sub(rf"(?<![\w]){re.escape(shape)}(?![\w])", VALUE, text)
    return text
