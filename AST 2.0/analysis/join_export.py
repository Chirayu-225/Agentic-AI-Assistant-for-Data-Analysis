"""
join_export.py - a join result as a CSV file, an Excel file, or a new dataset.

A new dataset is stored exactly like an upload (storage/local_store.py), so everything that follows an upload happens to it
too: the personal-data scan, the profile, cleaning, questions and further joins. Nothing is skipped because the app made it.
"""
from __future__ import annotations

import io

import pandas as pd

from ingestion.date_display import show_plain_dates
from storage import datasets, local_store, result_store, saved
from storage.database import DatabaseUnavailable

EXPIRED = "This result is no longer available. Run the query again, then export it."
# A result that was made a moment ago is in memory; a saved one is read from its file (storage/saved.py).
FILENAME = "join_result"
MAX_EXCEL_ROWS = 1_048_575
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _for_file(df: pd.DataFrame) -> pd.DataFrame:
    """Values as a person would write them: 2024-11-01 for a date, and 5 (not 5.0) in a whole-number column with blanks."""
    out = show_plain_dates(df).copy(deep=False)
    for i in range(out.shape[1]):
        col = out.iloc[:, i]
        if pd.api.types.is_float_dtype(col):
            present = col.dropna()
            if len(present) and (present.abs() < 2 ** 53).all() and (present == present.round()).all():
                out.isetitem(i, col.astype("Int64"))
    return out


def _is_formula(v) -> bool:
    """Text a spreadsheet would run as a formula. A number written as text (-5, +3.2) is not one."""
    if not isinstance(v, str) or not v.startswith(_FORMULA_START):
        return False
    try:
        float(v.replace(",", ""))
        return False
    except ValueError:
        return True


def to_csv(df: pd.DataFrame, for_spreadsheet: bool) -> bytes:
    """`for_spreadsheet`: the copy a person opens. It gets a marker so Excel reads accents correctly, and an apostrophe in
    front of text that would run as a formula. The copy kept as a dataset has neither: its values must not change."""
    out = _for_file(df)
    if not for_spreadsheet:
        return out.to_csv(index=False).encode("utf-8")
    for i in range(out.shape[1]):
        col = out.iloc[:, i]
        if not pd.api.types.is_numeric_dtype(col) and any(_is_formula(v) for v in col):
            out.isetitem(i, col.map(lambda v: "'" + v if _is_formula(v) else v))
    return out.to_csv(index=False).encode("utf-8-sig")


def to_excel(df: pd.DataFrame) -> bytes:
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    out = _for_file(df)
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Result")

    def cell(v):
        if v is None or v is pd.NA or (isinstance(v, float) and v != v):
            return None
        if hasattr(v, "item"):
            v = v.item()
        if isinstance(v, (bool, int, float)):
            return v
        text = WriteOnlyCell(sheet, value="".join(c for c in str(v) if c in "\t\n\r" or ord(c) >= 32)[:32767])
        text.data_type = "s"                    # always text, so "=1+1" stays what the data says
        return text
    sheet.append([cell(str(c)) for c in out.columns])
    for row in out.itertuples(index=False, name=None):
        sheet.append([cell(v) for v in row])
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def export_result(session_id: str, result_id: str, kind: str, about_people=lambda sources: True) -> dict:
    """{"success", "content", "mediaType", "filename"} for "csv" and "xlsx"; {"success", "url", "filename", ...} for
    "dataset"; {"success": False, "error"} otherwise. `about_people(dataset ids)`: whether one of them is. Then the new dataset is too."""
    recorded = saved.get_result(session_id, result_id)
    if recorded is None and getattr(session_id, "team", False):
        return {"success": False, "error": EXPIRED}         # in a team the record says who may have it, not the memory of this process
    df = result_store.get(session_id, result_id)
    if df is None:
        df = saved.load_table(session_id, result_id)        # after half an hour or a restart: the saved table
    if df is None:
        return {"success": False, "error": EXPIRED}
    if kind == "csv":
        return {"success": True, "content": to_csv(df, True), "mediaType": "text/csv; charset=utf-8", "filename": f"{FILENAME}.csv"}
    if kind == "xlsx":
        if len(df) > MAX_EXCEL_ROWS:
            return {"success": False, "error": f"Excel holds at most {MAX_EXCEL_ROWS:,} rows and this result has {len(df):,}. Export it as CSV."}
        return {"success": True, "content": to_excel(df), "filename": f"{FILENAME}.xlsx",
                "mediaType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    if kind != "dataset":
        return {"success": False, "error": "Choose CSV, Excel or a new dataset."}
    if df.empty:
        return {"success": False, "error": "This result has no rows, so it cannot be used as a dataset."}
    sources = [str(u.dataset_id) for u in recorded.used] if recorded else []
    try:
        url = datasets.save(session_id, to_csv(df, False), f"{FILENAME}.csv", "join", df.shape, origin=recorded.id if recorded else None,
                            made_from=(sources, not sources or about_people(sources)))
    except (local_store.UploadTooLarge, DatabaseUnavailable) as e:
        return {"success": False, "error": str(e)}
    return {"success": True, "url": url, "filename": f"{FILENAME}.csv", "rows": len(df), "columns": df.shape[1]}
