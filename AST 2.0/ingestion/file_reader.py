"""
file_reader.py — single shared entry point for turning uploaded file bytes
into a DataFrame, for every backend service that needs one.

WHY THIS EXISTS
    analysis_service.py, auto_analyze_service.py, and
    profile_service.py each had their own private `_read_csv(csv_bytes)`
    — identical copies of the same ~6 lines. That duplication is how a
    format gap like Excel support stayed invisible for so long: fixing it
    in one copy wouldn't have fixed the other three, and it's easy to
    forget one exists at all. One shared function, one place to extend.

FORMAT SUPPORT
    .csv / .txt  → pd.read_csv (utf-8, falling back to latin1 — the same
                   fallback the old per-service functions already had,
                   for files with e.g. Windows-1252 characters)
    .xlsx / .xls → pd.read_excel. If the workbook has exactly one sheet,
                   that sheet is used. If it has several — common for
                   dashboard-style workbooks that mix small pivot/summary
                   tabs with the real source data — the sheet with the
                   most rows is chosen automatically (see
                   _pick_best_excel_sheet's docstring for why row count,
                   not sheet order, is the right signal), and which
                   sheet was picked is printed server-side so it's never
                   a silent guess.

    Dispatch is by the filename's extension, not by sniffing file
    content — the frontend already has the filename on hand for every
    call site, and sniffing binary-vs-text is a much larger surface
    (magic bytes, encoding guesses) for marginal benefit here.
"""

from __future__ import annotations

import io
import re
import warnings

import pandas as pd

from data_cleaning import findings
from ingestion import workbook
from storage import text_files

MOST_WORKBOOK_CELLS = 30_000_000        # of one sheet, from its first cell to its last one
SUPPORTED_EXTENSIONS = (".csv", ".txt", ".xlsx", ".xls")

# Above this, route CSV/TXT files through DuckDB's own CSV engine
# (sandbox_limits.run_large_csv_sql_sandboxed) instead of pd.read_csv —
# see that function's module-level docstring for why. Deliberately CSV/
# TXT only: there's no equivalent out-of-core engine for Excel here, so
# XLSX/XLS still goes through pandas/openpyxl regardless of size — that
# stays a real, separate limitation (see README) rather than being
# silently papered over by this threshold.
LARGE_FILE_THRESHOLD_BYTES = 50 * 1024 * 1024  # 50MB


def should_use_large_csv_path(file_bytes: bytes, filename: str) -> bool:
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    return ext in ("csv", "txt") and len(file_bytes) > LARGE_FILE_THRESHOLD_BYTES


# Shared cap on how many rows of a query RESULT get serialized back to the
# frontend, in one place so analysis_service.py (single-dataset queries)
# and multi_table_service.py (joins) can't drift out of sync — same
# rationale as SUPPORTED_EXTENSIONS/LARGE_FILE_THRESHOLD_BYTES above:
# duplicating this constant is how one copy gets fixed and the other
# doesn't. Uncapped, a query whose answer happens to be a 200K-row table
# (a plausible result of a loose filter or a join with a wide fan-out,
# now MORE likely now that the large-CSV path allows bigger inputs in the
# first place) gets serialized to JSON in full and shipped to the
# browser — this is a response-size problem, not a sandbox memory
# problem, so it's enforced here, after the sandboxed query has already
# returned a real pandas DataFrame, not inside the sandbox itself.
# 5,000 rows comfortably covers what a human actually reads in a table
# UI; anything past that is a summarization/aggregation problem for the
# user's query to solve, not something worth shipping as raw rows.
MAX_RESULT_ROWS = 5000


def _pick_best_excel_sheet(file_bytes: bytes, xls: pd.ExcelFile) -> tuple[str, pd.DataFrame, list]:
    """A workbook built as a dashboard — pivot/summary tabs alongside the
    real source tables — is common in the wild, not an edge case: a
    coffee-sales workbook that prompted this function existing had
    'Dashboard', 'Country Barchart', and 'Total Sales' as small
    pre-computed summary tabs sitting right alongside the real data in
    'orders' (795 rows), 'customers' (1001 rows), and 'products' (49
    rows). Defaulting to sheet 0 — the naive choice — silently grabbed
    whichever tab happened to be first, which was a 7-row dashboard
    summary, not the dataset anyone actually wants analyzed.

    Instead: find the sheet with the most rows, then read ONLY that one
    with pandas. A summary/pivot tab is, by definition, smaller than the
    data it summarises, so the largest table in a workbook is in
    practice almost always the real underlying dataset.

    REVISED — this used to find "most rows" by calling pd.read_excel on
    EVERY sheet and comparing len(df), which means fully parsing every
    losing sheet too, in full, before throwing that work away. On a
    real 5-sheet, 18MB workbook (hotel_revenue_historical_full-2.xlsx —
    filed as a live bug: /api/profile timing out at 35s), that cost 42
    real seconds — reading three multi-decade sheets of ~22k/79k/41k
    rows each just to learn that the 79k-row one wins, before ever
    reading it "for real." Sheet ROW COUNTS are available essentially
    for free from the xlsx file's own dimension metadata via openpyxl in
    read_only mode (~15ms for this same 5-sheet workbook, measured) —
    pandas is only asked to actually parse the ONE sheet that wins.
    Dropped the total cost for that file from 42s to ~24s (just the
    winning sheet's own real parse time — openpyxl/pandas' per-cell
    overhead on 79k rows is the genuinely unavoidable part; see
    file_reader.py's module docstring and the Next.js client's
    /profile timeout, bumped alongside this fix for exactly this cost).

    KNOWN TRADE-OFF: ws.max_row is a fast proxy for "how many data rows
    does this sheet have," not a byte-identical guarantee — a sheet with
    stray formatting on an otherwise-empty trailing row can occasionally
    report a max_row slightly higher than the real last data row. This
    could, in a rare case, change WHICH sheet wins vs. the old exhaustive
    method. It can't affect the DATA returned for whichever sheet does
    win, since that sheet is still read for real with pd.read_excel —
    only the selection heuristic changed, not the correctness of reading
    the sheet once selected.
    """
    import openpyxl

    best_name, best_row_count = None, -1
    with_rows = []                       # the sheets that hold a table: more than one is said, not only chosen
    try:
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        try:
            for name in wb.sheetnames:
                try:
                    ws = wb[name]
                    # max_row includes the header row, so subtract 1 for
                    # an actual data-row count; a header-only or fully
                    # empty sheet lands at <= 0, treated as empty below,
                    # same as the old df.empty check.
                    row_count = (ws.max_row or 0) - 1
                except Exception:
                    continue
                if row_count >= 1 and (ws.max_column or 0) >= 2:
                    with_rows.append(name)
                if row_count > best_row_count:
                    best_name, best_row_count = name, row_count
        finally:
            wb.close()
    except Exception:
        # The fast dimension scan itself failed (a workbook openpyxl's
        # read-only mode chokes on for some reason pd.read_excel
        # wouldn't) — fall through to the sheet-0 fallback below rather
        # than a half-finished, possibly-wrong pick.
        best_name = None

    if best_name is None or best_row_count <= 0:
        # Every sheet looked empty (or the scan above failed entirely) —
        # fall back to sheet 0 as-is so the caller gets a clear pandas-
        # level error rather than this function silently guessing.
        return xls.sheet_names[0], _read_sheet(xls, 0), []

    return best_name, _read_sheet(xls, best_name), with_rows


def _read_sheet(xls: pd.ExcelFile, sheet) -> pd.DataFrame:
    """One sheet with every cell as Excel stores it. A cell of TEXT that looks like a number is turned into one only when nothing
    is lost: pandas would read the text 00123 as 123."""
    from data_cleaning.number_text import looks_like_codes
    df = pd.read_excel(xls, sheet_name=sheet, dtype=object)
    for j in range(df.shape[1]):
        s = df.iloc[:, j]
        if not pd.api.types.is_object_dtype(s):
            continue
        typed = s.infer_objects()
        if pd.api.types.is_object_dtype(typed) or pd.api.types.is_string_dtype(typed):
            texts = [v for v in s if isinstance(v, str)]
            if not looks_like_codes(texts) and not any(isinstance(v, bool) for v in s):
                try:
                    typed = pd.to_numeric(s)
                except (ValueError, TypeError):
                    pass
        df.isetitem(j, typed)
    return df


def _fast_excel_engine():
    """'calamine' when python-calamine is installed and pandas can use it."""
    try:
        import python_calamine  # noqa: F401
        major, minor = (int(x) for x in pd.__version__.split(".")[:2])
        if (major, minor) >= (2, 2):
            return "calamine"
    except Exception:
        pass
    return None


def _say(df: pd.DataFrame, notes: list, found: list) -> None:
    """Adds lines for the cleaning report and findings to a table that was just read."""
    if notes:
        df.attrs["reader_notes"] = [*df.attrs.get("reader_notes", []), *notes]
    if found:
        findings.add(df, found)


def _read_excel_with_engine(file_bytes: bytes, filename: str, engine, na_policy: str = "legacy"):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        xls = pd.ExcelFile(io.BytesIO(file_bytes), engine=engine) if engine else pd.ExcelFile(io.BytesIO(file_bytes))
        if len(xls.sheet_names) == 1:
            df = _read_sheet(xls, 0)
            return _restore_excel_na(df, file_bytes, xls.sheet_names[0], engine, na_policy)

        sheet_name, df, with_rows = _pick_best_excel_sheet(file_bytes, xls)
        df = _restore_excel_na(df, file_bytes, sheet_name, engine, na_policy)
        if len(with_rows) > 1:
            others = ", ".join(f"“{n}”" for n in with_rows if n != sheet_name)
            words = f"The workbook has {len(with_rows)} sheets with a table. “{sheet_name}” is used, because it has the most rows"
            _say(df, [f"⚠ {words}. Not used: {others}"], [findings.Finding("sheet", findings.FOUND, "", 1, words, True)])
        print(
            f"[file_reader] '{filename}' has {len(xls.sheet_names)} sheets "
            f"{xls.sheet_names} — auto-selected '{sheet_name}' ({len(df)} rows) "
            f"as the largest data sheet ({engine or 'openpyxl'}).",
            flush=True,
        )
        return df


def _restore_excel_na(df: pd.DataFrame, file_bytes: bytes, sheet, engine, na_policy: str) -> pd.DataFrame:
    """The safe policy for Excel: a real "NA" / "None" text cell (North America in a TERRITORY column) is put back after
    pandas read it as missing, by the same fail-closed second read the CSV path uses (missing_tokens.py). Any problem
    leaves the legacy read untouched. The legacy policy does nothing."""
    if na_policy != "safe":
        return df

    def reread(columns: list) -> pd.DataFrame:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            return pd.read_excel(io.BytesIO(file_bytes), sheet_name=sheet, usecols=columns, dtype=str, na_filter=False,
                                 **({"engine": engine} if engine else {}))

    try:
        return _restore_real_na_tokens(df, file_bytes, {}, reread=reread)
    except Exception:  # noqa: BLE001  never let the restore break a read
        return df


def read_tabular_file(file_bytes: bytes, filename: str) -> pd.DataFrame:
    """Parse an uploaded CSV/TXT/Excel file into a DataFrame, reusing a
    recent parse of the exact same bytes when there is one (cache_layer.
    frame_cache). Parsing is the dominant cost of most endpoints — ~24s
    for the large Excel sheet in the live timeout bug — and the same file
    used to be re-parsed by /profile, /clean, /auto-analyze
    and every follow-up. The cache returns a COPY, keyed on a digest of
    the bytes, so it can't go stale or leak mutations between requests.
    Errors are never cached.
    """
    from storage import cache_layer
    from data_cleaning.missing_tokens import APP_NA_POLICY

    # THE choke point for the app's NA policy: every app read goes through here, so the app asks for "safe" (a real
    # "NA" such as North America is kept; see missing_tokens.py) in exactly one place. Library code that calls
    # _read_tabular_file_uncached directly (the scorer, the benchmark, the experiment harness) keeps "legacy".
    # (A stand-in for the parser that does not know about policies, such as the counting stub in
    # test_cache_layer.py, is called the way it always was and cached as legacy.)
    import inspect
    reader = _read_tabular_file_uncached
    takes_policy = "na_policy" in inspect.signature(reader).parameters

    def parse(data: bytes, name: str) -> pd.DataFrame:
        return reader(data, name, na_policy=APP_NA_POLICY) if takes_policy else reader(data, name)

    return cache_layer.cached_parse(file_bytes, filename, parse, na_policy=APP_NA_POLICY if takes_policy else "legacy")


_DELIMITER_CANDIDATES = (";", "\t", "|")
_DELIMITER_SAMPLE_BYTES = 64 * 1024


def detect_delimiter(file_bytes: bytes) -> str:
    """The field separator of a CSV/TXT file. A comma unless the first lines clearly use another one: the header and at
    least 80% of the sampled lines must split into the same number (2 or more) of fields with that separator, and a comma
    must NOT do so. So every comma file reads exactly as before, and a semicolon, tab or pipe file (common in European
    exports) is no longer read as one wide column. Never raises."""
    import csv
    try:
        cut = len(file_bytes) > _DELIMITER_SAMPLE_BYTES
        text = file_bytes[:_DELIMITER_SAMPLE_BYTES].decode("utf-8", errors="replace").lstrip("\ufeff")
        lines = text.splitlines()
        if cut and len(lines) > 1:
            lines = lines[:-1]                                   # the last line of a cut sample is incomplete
        lines = [ln for ln in lines if ln.strip()][:30]
        if len(lines) < 2:
            return ","

        def consistent(delim: str) -> int:
            counts = []
            for ln in lines:
                try:
                    counts.append(len(next(csv.reader([ln], delimiter=delim))))
                except (csv.Error, StopIteration):
                    counts.append(0)
            n = counts[0]
            return n if n >= 2 and sum(c == n for c in counts) >= 0.8 * len(counts) else 0

        if consistent(","):
            return ","
        best = max(_DELIMITER_CANDIDATES, key=consistent)
        return best if consistent(best) else ","
    except Exception:  # noqa: BLE001  detection must never break a read
        return ","


def _restore_real_na_tokens(df: pd.DataFrame, file_bytes: bytes, read_kwargs: dict, reread=None) -> pd.DataFrame:
    """The "safe" policy's second pass for CSV: put back a real "NA" / "None" that pandas read as missing (see
    missing_tokens.py for the rule and the fail-closed checks). `read_kwargs` are the kwargs of the first read that
    worked (today: the encoding), so the second read parses the file the same way."""
    from data_cleaning import missing_tokens

    if reread is None:
        def reread(columns: list) -> pd.DataFrame:
            return pd.read_csv(io.BytesIO(file_bytes), usecols=columns, dtype=str, na_filter=False, **read_kwargs)

    result = missing_tokens.restore_ambiguous_tokens(df, reread)
    if result.fallback_reason:
        print(f"[file_reader] NA restore skipped ({result.fallback_reason}); using the legacy read.", flush=True)
        return df
    out = result.df
    notes = [missing_tokens.marker_note(col, token, n) for (col, token), n in sorted(result.markers.items())]
    if notes:
        out.attrs["na_notes"] = notes
    return out


# Bytes that can be a code: a zero in front of another digit, 16 digits or more, or 1E5. Only a file that has one is looked at again.
_MAYBE_CODES = re.compile(rb"(?<![\d.\-/:])0\d|\d{16}|\d[eE][+-]?\d")


def _keep_codes(df: pd.DataFrame, file_bytes: bytes, read_kwargs: dict) -> pd.DataFrame:
    """Puts back the text of number columns that hold codes. pandas reads 00123 as 123 and 1E5 as 100000, and with one blank in
    the column 1234567890123456789 loses its last digits. By then the value is gone, so the file is read again as text."""
    from data_cleaning.number_text import looks_like_codes
    number = [j for j in range(df.shape[1]) if pd.api.types.is_numeric_dtype(df.iloc[:, j]) and not pd.api.types.is_bool_dtype(df.iloc[:, j])]
    if not number or not _MAYBE_CODES.search(file_bytes):
        return df
    text = pd.read_csv(io.BytesIO(file_bytes), usecols=number, dtype=str, **{k: v for k, v in read_kwargs.items() if k != "usecols"})
    if len(text) != len(df):
        raise ValueError("the file could not be read twice in the same way")
    for k, j in enumerate(number):
        if looks_like_codes(text.iloc[:, k].dropna().unique()):
            df.isetitem(j, text.iloc[:, k].set_axis(df.index))
    return df


_MAYBE_GROUPS = re.compile(rb"(?<![\d.])[1-9]\d{0,2}\.\d{3}(?!\d)")
_GROUPS = r"-?[1-9]\d{0,2}(?:\.\d{3})+"


def _keep_groups(df: pd.DataFrame, file_bytes: bytes, read_kwargs: dict, semicolons: bool) -> pd.DataFrame:
    """Puts back the text of number columns where 1.200 can be 1,200. pandas reads it as 1.2 and nobody is asked. In a file with
    semicolons, or beside a column with 12,50, the point often separates thousands. So the column stays text, and the cleaning asks
    (number_text.py). It stays a number when the file has an answer: a value such as 12.5 or 0.250 in the same column, or in another one
    while no column has a decimal comma."""
    from data_cleaning.cleaning import _shows_decimal_comma
    if not _MAYBE_GROUPS.search(file_bytes):
        return df
    comma = _shows_decimal_comma(df, [c for c in df.columns if not isinstance(df[c], pd.DataFrame) and (df[c].dtype == object or pd.api.types.is_string_dtype(df[c]))])
    number = [j for j in range(df.shape[1]) if pd.api.types.is_float_dtype(df.iloc[:, j])]
    if not number or not (semicolons or comma):
        return df
    text = pd.read_csv(io.BytesIO(file_bytes), usecols=number, dtype=str, **{k: v for k, v in read_kwargs.items() if k != "usecols"})
    if len(text) != len(df):
        raise ValueError("the file could not be read twice in the same way")
    unclear, decimals = [], False
    for k, j in enumerate(number):
        s = text.iloc[:, k].dropna().str.strip()
        points = s[s.str.contains(".", regex=False)]
        if len(points) and points.str.fullmatch(_GROUPS).all():
            unclear.append((k, j))
        else:
            decimals = decimals or len(points) > 0
    if decimals and not comma:
        return df
    for k, j in unclear:
        df.isetitem(j, text.iloc[:, k].set_axis(df.index))
    return df


def _fields_without_a_name(file_bytes: bytes, read_kwargs: dict) -> int:
    """How many fields the first data line has more than the header: so many columns does pandas take as row names. The index of
    its table cannot be asked: row names 1, 3, 5 look like a plain one."""
    import csv
    with io.TextIOWrapper(io.BytesIO(file_bytes), encoding=read_kwargs.get("encoding", "utf-8-sig"), errors="replace", newline="") as f:
        lines = (row for row in csv.reader(f, delimiter=read_kwargs.get("sep", ",")) if row and not (len(row) == 1 and not row[0].strip()))
        try:
            header, first = next(lines, []), next(lines, [])
        except csv.Error:
            return 0
    return max(0, len(first) - len(header)) if header else 0


def _read_csv(file_bytes: bytes, read_kwargs: dict) -> tuple[pd.DataFrame, dict, list]:
    """-> (table, the arguments that worked, notes). When every line has one field more than the header, pandas takes the first
    column as row names and every value moves under the wrong name; here the last column gets a name of its own."""
    notes = []
    try:
        df = pd.read_csv(io.BytesIO(file_bytes), **read_kwargs)
    except UnicodeDecodeError:
        read_kwargs = {**read_kwargs, "encoding": "latin1"}
        df = pd.read_csv(io.BytesIO(file_bytes), **read_kwargs)
        notes.append("⚠ The file is not UTF-8. It was read as Latin-1: check letters with accents")
    if (extra := _fields_without_a_name(file_bytes, read_kwargs)) and df.shape[1] + extra <= 5000:
        names = [str(c) for c in df.columns] + [f"column_{len(df.columns) + k + 1}" for k in range(extra)]
        read_kwargs = {**read_kwargs, "header": 0, "names": names}
        df = pd.read_csv(io.BytesIO(file_bytes), **read_kwargs)
        blank = [c for c in names[-extra:] if df[c].isna().all()]
        if len(blank) == extra:
            read_kwargs = {**read_kwargs, "usecols": names[:-extra]}
            df = df[names[:-extra]]
        else:
            notes.append("⚠ The lines have more fields than the header. The last column got a name of its own; check that every name stands over the right column")
    return df, read_kwargs, notes


def _read_tabular_file_uncached(file_bytes: bytes, filename: str, na_policy: str = "legacy") -> pd.DataFrame:
    """Raises ValueError for an unrecognised extension, or whatever
    pandas/openpyxl raises for a file that doesn't parse — callers
    already wrap this in their own try/except and turn it into a
    {"success": False, "error": ...} response, so no extra handling
    is added here.

    na_policy: "legacy" (the default) is the original behaviour, unchanged. "safe" is what the app asks for through
    read_tabular_file: for CSV/TXT a real "NA" / "None" (such as North America in a TERRITORY column) is put back
    after pandas turned it into a missing value. Excel gets the same second read for a real NA (see _restore_excel_na)."""
    from data_cleaning.missing_tokens import check_policy
    check_policy(na_policy)
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""

    if ext in ("xlsx", "xls"):
        # openpyxl warns about workbook features it doesn't support
        # (slicers, some chart extensions) that have nothing to do with
        # the data being read — real noise, not a signal, so it's
        # suppressed the same way the equally-harmless datetime-parse
        # warning is in cleaning.py.
        # PERFORMANCE: openpyxl parses cell-by-cell in pure Python (~15-60s for
        # an 80k-row sheet). python-calamine (a Rust reader, pandas >= 2.2) does
        # the same job 5-20x faster. Used when installed; any failure falls back
        # to openpyxl, so behaviour is identical and nothing new is required.
        workbook.look(file_bytes, MOST_WORKBOOK_CELLS)              # one value in the last cell of a sheet would take all the memory
        engines = [e for e in (_fast_excel_engine(), None) if e is not None] + [None]
        last_exc = None
        for engine in engines:
            try:
                return _read_excel_with_engine(file_bytes, filename, engine, na_policy)
            except Exception as e:  # noqa: BLE001 — retried with the next engine
                last_exc = e
                if engine is not None:
                    print(f"[file_reader] {engine} failed ({e}); falling back to openpyxl", flush=True)
                    continue
                raise
        raise last_exc  # pragma: no cover

    if ext in ("csv", "txt"):
        file_bytes = text_files.as_utf8(file_bytes)                 # a file that was stored before it was turned into UTF-8 on arrival
        reader_notes: list = []
        found: list = []
        semicolons = False
        if na_policy == "safe":
            # STRUCTURE first (stage0_bridge.py): junk lines above the header, footer notes, a "Total" row, rows with an
            # extra field. It returns None when the file has no structural defect, so a clean file reads exactly as before,
            # and it never raises. The legacy policy does not call it.
            from data_cleaning import stage0_bridge
            repaired, reader_notes, info = stage0_bridge.repair(file_bytes)
            found = info.get("findings", [])
            semicolons = info.get("delimiter") == ";"
            if repaired is not None:
                file_bytes = repaired
        read_kwargs: dict = {}
        delim = detect_delimiter(file_bytes)
        if delim != ",":
            read_kwargs["sep"] = delim
            semicolons = semicolons or delim == ";"
            name = {";": "semicolon", "\t": "tab", "|": "pipe"}.get(delim, delim)
            reader_notes = list(reader_notes) + [f"✓ Read the file as {name}-separated"]
        df, read_kwargs, more = _read_csv(file_bytes, read_kwargs)
        reader_notes = [*reader_notes, *more]
        df = _keep_codes(df, file_bytes, read_kwargs)
        df = _keep_groups(df, file_bytes, read_kwargs, semicolons)
        if na_policy == "safe":
            df = _restore_real_na_tokens(df, file_bytes, read_kwargs)
            _say(df, reader_notes, found)                       # shown in the cleaning report (cleaning.py)
        if semicolons:
            df.attrs["semicolons"] = True                       # such a file often writes 12,50 for twelve and a half
        return df

    raise ValueError(
        f"Unsupported file type '.{ext}' — expected one of "
        f"{', '.join(SUPPORTED_EXTENSIONS)}."
    )
