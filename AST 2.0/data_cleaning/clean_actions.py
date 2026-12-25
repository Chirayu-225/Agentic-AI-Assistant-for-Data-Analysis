"""
clean_actions.py - the cleaning log as one entry per action, each naming the column(s) it touched and how many rows.

rule_based_clean() writes plain text lines, and those lines are frozen by the golden test, so they are not changed here.
This module reads them next to the raw and cleaned tables and adds what the text leaves out: which column was dropped,
how many rows a conversion touched. The report groups the entries by column.

Each entry: {"columns": [names], "text": short wording, "rows": int or None, "warn": bool, "kind": str}.
kind is "missing" for "N blanks left in a column" (the report updates it once the agent fills some), else "other".
"columns" is empty for an action on whole rows (empty rows, duplicates, header).
"""
from __future__ import annotations

import re

import pandas as pd

from data_cleaning import row_trace

_QUOTED = re.compile(r"'([^']+)'")
# "3 value(s)", "2 exact duplicate row(s)". A number without such a word after it is an example from the file: "(12,50)".
_NUMBER = re.compile(r"(?<![\w.,])(\d[\d,]*) (?:[a-z/-]+ ){0,4}?(?:value|row|cell|column|null|record)", re.I)


def _norm(name) -> str:
    return str(name).strip().lower().replace(" ", "_")


def _count(text: str) -> int | None:
    m = _NUMBER.search(text)
    return int(m.group(1).replace(",", "")) if m else None


def _present(df: pd.DataFrame, col: str) -> int | None:
    return int(df[col].notna().sum()) if col in df.columns else None


def _dropped_columns(raw: pd.DataFrame, cleaned: pd.DataFrame) -> list:
    """Columns of the raw table that were empty everywhere and are gone from the cleaned one."""
    kept = {str(c) for c in cleaned.columns}
    out = []
    for c in raw.columns:
        if raw[c].isna().all() and _norm(c) not in kept:
            out.append(_norm(c))
    return out


def _changed_cells(raw: pd.DataFrame, cleaned: pd.DataFrame, col: str) -> int | None:
    """Cells of `col` whose text differs from the raw cell of the same row (rows matched through source_rows)."""
    src = row_trace.of(cleaned)
    by_norm = {_norm(c): c for c in raw.columns}
    if src is None or col not in cleaned.columns or col not in by_norm or len(src) != len(cleaned):
        return None
    try:
        before = raw[by_norm[col]].iloc[list(src)].reset_index(drop=True)
    except Exception:  # noqa: BLE001 - a mismatch only costs the count
        return None
    after = cleaned[col].reset_index(drop=True)
    both = before.notna() & after.notna()
    return int((before[both].astype(str).str.strip() != after[both].astype(str)).sum())


def build_actions(log: list, raw: pd.DataFrame, cleaned: pd.DataFrame) -> list:
    known = {str(c) for c in cleaned.columns} | {_norm(c) for c in raw.columns}
    out = []
    for line in log or []:
        line = str(line)
        warn = line.startswith("⚠")
        body = line.lstrip("✓⚠ ").strip()
        cols = [c for c in _QUOTED.findall(body) if c in known]
        cols = list(dict.fromkeys(cols))
        rows = _count(body)
        text = body
        kind = "other"

        if body.startswith("Dropped") and "fully-empty column" in body:
            cols = _dropped_columns(raw, cleaned)
            text, rows = "dropped: every value was empty", len(raw)
        elif body.startswith("Dropped") and "fully-empty row" in body:
            text = f"{rows:,} fully empty rows dropped" if rows is not None else body
        elif m := re.match(r"'([^']+)' has (\d[\d,]*) missing value", body):
            cols, rows = [m.group(1)], int(m.group(2).replace(",", ""))
            text, kind = f"{rows:,} missing values left blank by this step", "missing"
        elif body.startswith("Normalised column names"):
            cols = [str(c) for c in cleaned.columns if str(c) not in {str(r) for r in raw.columns}]
            text, rows = "name tidied (lowercase, underscores)", None
        elif body.startswith("Promoted row 0"):
            text, rows = "first row used as the column names", 1
        elif body.startswith("Treated") and "identifier" in body:
            text, rows = "kept as text: an identifier, not a quantity", _present(cleaned, cols[0]) if cols else None
        elif body.startswith("Converted percentages"):
            text, rows = "percentages read as numbers (5% → 5)", _present(cleaned, cols[0]) if cols else None
        elif m := re.match(r"Parsed (currency|numeric) values", body):
            text = "currency values read as numbers" if m.group(1) == "currency" else "text read as numbers"
            rows = _present(cleaned, cols[0]) if cols else None
        elif body.startswith("Parsed dates"):
            note = body.split(":", 1)[1].strip() if ":" in body else ""
            text = "read as dates" + (f" ({note})" if note else "")
            rows = _present(cleaned, cols[0]) if cols else None
        elif body.startswith("Merged spelling variants"):
            text = "spelling variants merged: " + body.split(":", 1)[1].strip() if ":" in body else body
            rows = _changed_cells(raw, cleaned, cols[0]) if cols else None
        elif "mixes currencies" in body or (cols and body.startswith(f"'{cols[0]}' mixes")):
            rows = _present(cleaned, cols[0]) if cols else None
            text = body.split(f"'{cols[0]}' ", 1)[1] if cols and body.startswith(f"'{cols[0]}' ") else body
        elif rows is None and len(cols) == 1:
            rows = _present(cleaned, cols[0])
        if cols and text is body and body.startswith(f"'{cols[0]}'"):
            text = body[len(cols[0]) + 2:].lstrip(": ").strip()      # the column is shown on its own
        out.append({"columns": cols, "text": text, "rows": rows, "warn": warn, "kind": kind})
    return out
