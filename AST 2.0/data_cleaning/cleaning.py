"""
cleaning.py — Deterministic rule-based data cleaning pipeline.

Runs before the LLM pass. Handles all known, pattern-matchable
data quality issues without any LLM involvement.
"""

import re
import unicodedata
from collections import Counter

import pandas as pd
import numpy as np

from data_cleaning import findings, number_text, total_rows
from data_cleaning.date_text import LOOKS_LIKE_MONTH_YEAR, clock_of, low_years, read_dates, two_digit_year
from data_cleaning.findings import FOUND, Finding
from data_cleaning.missing_tokens import AMBIGUOUS_TOKENS, ambiguous_is_marker, check_policy, kept_note


_SENTINELS = {"nan", "none", "null", "n/a", "na", "--", "-", "", "nat"}
# What stays "always missing" when the NA policy is "safe" and a column's "na" / "none" are real values.
_UNAMBIGUOUS_SENTINELS = _SENTINELS - AMBIGUOUS_TOKENS

_DATE_LIKE = (
    r"(?i)^\s*(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"          # 2026-03-05, 2026/03/05
    r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}"               # 05/03/2026
    r"|\d{1,2}\s+[A-Za-z]{3,9}\.?,?\s+\d{2,4}"        # 05 Mar 2026
    r"|[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{2,4}"        # Mar 5, 2026
    r"|\d{4}[-/]\d{1,2}|\d{1,2}[-/]\d{4}"              # 2026-03, 03/2026 (a month)
    rf"|{LOOKS_LIKE_MONTH_YEAR})"                          # Mar 2026, Mar-26
    r"(?:[ T]+\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\s*[AaPp]\.?[Mm]\.?)?)?\s*$"   # optional time
)


def clean_names(columns) -> list[str]:
    """Lower case with underscores, and no name twice: "Amount" beside "amount" is "amount_2"."""
    plain = [str(c).strip().lower().replace(" ", "_") for c in columns]
    taken, out = set(plain), []
    seen = set()
    for name in plain:
        new, k = name, 2
        while new in seen:
            new, k = (f"{name}_{k}" if f"{name}_{k}" not in taken else new), k + 1
        seen.add(new)
        out.append(new)
    return out


_BLANK_TEXT = {"", "nan", "none", "null", "nat"}
_NUMERIC_DATE = re.compile(r"^\s*(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?:[ T]+(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?:\s*([AaPp])\.?[Mm]\.?)?)?\s*$")
BOTH_ORDERS = "day and month can be read both ways (both are 12 or less, and no value shows the order)"
_YEAR = re.compile(r"(?<!\d)(1[6-9]\d\d|2[01]\d\d)(?!\d)")


def _parse_dates_ex(series: pd.Series, years: frozenset = frozenset()):
    """Parses a date column with ONE convention for the whole column.

    Numeric dates like 05/03/2026 are ambiguous: 5 March (day-first, the Indian/UK convention) or 3 May (month-first, US).
    The column's convention is decided once, from all its values: any first part > 12 means day-first; any second part > 12
    means month-first; both at once means the column itself is inconsistent and it is NOT parsed. If nothing decides it, the
    order is not guessed: those values are ambiguous (except 05/05/2026, which is one day either way). ISO (2026-03-05) and
    named-month dates are unambiguous and parsed as-is. A time after the date is kept.

    `years` are the four-digit years of the rest of the file. A year of two digits is read only when one century fits them,
    or when it is so low that the last century is unlikely (see date_text.two_digit_year).

    Values with no day or no year are read one at a time by data_cleaning.date_text. A value that is not a date never stops
    the step.

    Returns (parsed dates, note for the cleaning log - '' if nothing to say, ambiguous mask, unreadable mask)."""
    text = series.astype(str).str.strip()
    ambiguous = pd.Series(False, index=series.index)
    unreadable = pd.Series(False, index=series.index)
    parts = text.str.extract(_NUMERIC_DATE)
    numeric = parts[0].notna()
    notes = []
    years = frozenset(years) | {int(y) for t in text[~series.isna()].unique() for y in _YEAR.findall(t)}
    out = pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns]")
    if numeric.any():
        num = parts.loc[numeric]
        first, second = pd.to_numeric(num[0]), pd.to_numeric(num[1])
        day_first_evidence = bool((first > 12).any())
        month_first_evidence = bool((second > 12).any())
        if day_first_evidence and month_first_evidence:
            return out, ("mixes day-first and month-first dates (e.g. both 25/03 and 03/25) — "
                         "left as text; fix the source so one convention is used"), ambiguous, unreadable
        undecided = pd.Series(False, index=num.index)
        if month_first_evidence:
            notes.append("read as month-first (MM/DD/YYYY): some values have a day part above 12")
        elif day_first_evidence:
            notes.append("read as day-first (DD/MM/YYYY): some values have a day above 12")
        else:
            undecided = first != second
            if undecided.any():
                notes.append(f"{int(undecided.sum()):,} value(s) were not guessed: {BOTH_ORDERS}")
        day, month = (second, first) if month_first_evidence else (first, second)
        short = num[2].str.len() == 2
        year = pd.to_numeric(num[2]).astype(float)
        if short.any():
            years = years or low_years(int(y) for y in num.loc[short, 2].unique())
            century = {y: two_digit_year(int(y), years) for y in num.loc[short, 2].unique()}
            year[short] = num.loc[short, 2].map(century).astype(float)
            unsure = int((year.isna() & short).sum())
            if unsure:
                notes.append(f"{unsure:,} value(s) have a year of two digits that fits two centuries, so they were not guessed")
        clocks = {k: clock_of(k) for k in set(map(tuple, num[[3, 4, 5, 6]].astype(object).where(num[[3, 4, 5, 6]].notna(), None).values.tolist()))}
        times = [clocks[tuple(k)] for k in num[[3, 4, 5, 6]].astype(object).where(num[[3, 4, 5, 6]].notna(), None).values.tolist()]
        bad_clock = pd.Series([c is None for c in times], index=num.index)
        seconds = pd.Series([0 if c is None else c[0] * 3600 + c[1] * 60 + c[2] for c in times], index=num.index)
        stamps = pd.to_datetime(pd.DataFrame({"year": year, "month": month, "day": day}), errors="coerce")
        stamps = (stamps + pd.to_timedelta(seconds, unit="s")).where(~undecided & ~bad_clock)
        out.loc[numeric] = stamps.astype("datetime64[ns]")
        ambiguous.loc[numeric] = undecided | year.isna()
        unreadable.loc[numeric] = out[numeric].isna() & ~ambiguous[numeric]
    blank = series.isna() | text.str.lower().isin(_BLANK_TEXT)
    rest = ~numeric & ~blank
    if rest.any():
        read = read_dates(text[rest], years)
        out.loc[rest] = read.values
        ambiguous.loc[rest] = read.ambiguous
        unreadable.loc[rest] = read.unreadable
        if read.note:
            notes.append(read.note)
    return out, "; ".join(notes), ambiguous, unreadable


def _parse_dates(series: pd.Series) -> tuple[pd.Series, str]:
    """(parsed dates, note) — see _parse_dates_ex."""
    out, note, _, _ = _parse_dates_ex(series)
    return out, note


def _keep_unparsed(df_c: pd.DataFrame, col: str, original: pd.Series, parsed: pd.Series,
                   present: pd.Series, what: str, log: list, ambiguous: pd.Series | None = None) -> str:
    """A non-blank cell that couldn't be converted ('pending', 'TBD') is not
    the same as an empty cell. Keep its original text in a side column and
    name it in the log, instead of silently turning it into a blank. Returns the name of the side column, or ""."""
    lost = present & parsed.isna()
    n = int(lost.sum())
    if not n:
        return ""
    unsure = (lost & ambiguous) if ambiguous is not None else lost & False
    n_unsure = int(unsure.sum())
    n = n - n_unsure
    side = f"{col}_original"
    k = 2
    while side in df_c.columns:
        side = f"{col}_original_{k}"
        k += 1
    df_c[side] = original.where(lost)
    if n:
        examples = ", ".join(repr(v) for v in original[lost & ~unsure].astype(str).unique()[:4])
        log.append(f"⚠ {n} value(s) in '{col}' aren't {what} ({examples}) — blank in '{col}', "
                   f"original text kept in '{side}'")
    if n_unsure:
        examples = ", ".join(repr(v) for v in original[unsure].astype(str).unique()[:4])
        log.append(f"⚠ {n_unsure} ambiguous value(s) in '{col}' ({examples}) were not guessed — blank in '{col}', "
                   f"original text kept in '{side}'")
    return side


_JOIN = re.compile(r"(?<=[A-Za-z])[-_](?=[A-Za-z])")
_LAST_STOP = re.compile(r"(?<=[A-Za-z]{4})\.$")


def _category_key(value: str) -> str:
    """'Mid Market', 'mid-market', ' MID-MARKET ' -> 'mid market'. Only case, spaces, a hyphen between two letters and a full
    stop after a whole word are left out. Every other sign is part of the value: A+ and A-, C, C++ and C#, Plan 1.5 and
    Plan 15 are different things. Text in any other alphabet, or with an accent, is equal only to itself."""
    text = unicodedata.normalize("NFC", str(value)).strip()
    if not text.isascii():
        return text
    return " ".join(_JOIN.sub(" ", _LAST_STOP.sub("", text)).lower().split())


def _merge_category_variants(col: pd.Series):
    """Merges values of a low-cardinality text column that differ only in case, spaces, a hyphen between two letters or a full
    stop after a word ("North" / "north " / "NORTH."). Each group takes its most common spelling. An abbreviation is never
    joined with a longer word: "S." may be Support as well as Sales. Returns (new column, short description) or None."""
    present = col.dropna().astype(str)
    present = present[~present.str.lower().isin(_SENTINELS)]
    n_unique = present.nunique()
    if n_unique < 2:
        return None
    # A category has few distinct values once case/spacing/punctuation are
    # ignored. Judged on those normalised keys (not raw spellings), so a
    # small table full of variants still qualifies, while free text and
    # IDs (nearly every value distinct) never do.
    keys = present.map(_category_key)
    n_keys = keys.nunique()
    if n_keys > 60 or n_keys > max(10, 0.5 * len(present)):
        return None
    # Values that are really numbers or amounts ("$1,000", "₹1,000",
    # "1.000") reduce to the same digits — merging them would silently
    # rewrite one currency or number as another. Never treat those as
    # spelling variants (found in review: a mixed ₹/$ column had '$1,000'
    # rewritten as '₹1,000').
    if (keys.map(lambda k: number_text.read_cell(k) is not None)).mean() >= 0.5:
        return None

    counts = present.value_counts()
    groups: dict[str, list[str]] = {}
    for value in counts.index:  # most common first
        key = _category_key(value)
        if key:
            groups.setdefault(key, []).append(value)

    mapping, merged_examples = {}, []
    for key, spellings in groups.items():
        canonical = max(spellings, key=lambda v: counts.get(v, 0))
        variants = [v for v in spellings if v != canonical]
        for v in spellings:
            mapping[v] = canonical
        if variants:
            merged_examples.append(f"{' / '.join(repr(v) for v in variants[:3])} → {canonical!r}")
    if not merged_examples:
        return None
    new_col = col.map(lambda v: mapping.get(str(v), v) if pd.notna(v) else v)
    return new_col, "; ".join(merged_examples[:4]) + (" …" if len(merged_examples) > 4 else "")


_CURRENCY_LABELS = {"INR": "₹ (INR)", "USD": "$ (USD)", "$": "$ (USD)", "EUR": "€ (EUR)", "GBP": "£ (GBP)", "¥": "¥"}


def detect_currencies(raw_df: pd.DataFrame) -> dict:
    """{normalised column name: currency label} for columns whose raw text
    carries currency markers — e.g. {'amount': '₹ (INR)'}. Read from the
    RAW frame, because cleaning strips the symbols. Used so insight text
    states the data's real currency instead of assuming dollars."""
    found = {}
    # A column NAME can state the currency even when cells are bare numbers
    # ("amount_inr", "price_usd", "cost_in_rupees").
    name_tokens = {"inr": "₹ (INR)", "rupee": "₹ (INR)", "rupees": "₹ (INR)", "rs": "₹ (INR)",
                   "usd": "$ (USD)", "dollar": "$ (USD)", "dollars": "$ (USD)",
                   "eur": "€ (EUR)", "euro": "€ (EUR)", "euros": "€ (EUR)", "gbp": "£ (GBP)"}
    names = clean_names(raw_df.columns)
    for col, name in zip(raw_df.columns, names):
        toks = re.split(r"[^a-z0-9]+", str(col).lower())
        for t in toks:
            if t in name_tokens:
                found[name] = name_tokens[t]
                break
    for j, name in enumerate(names):
        if name in found:
            continue
        series = raw_df.iloc[:, j]
        if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
            continue
        text = series.dropna().astype(str).head(2000)
        if text.empty:
            continue
        seen = Counter()
        for t, n in text.value_counts().items():
            cell = number_text.read_cell(t)
            if cell is not None and cell.currency:
                seen[cell.currency] += int(n)
        if seen and seen.most_common(1)[0][1] >= 0.2 * len(text):
            code = seen.most_common(1)[0][0]
            found[name] = _CURRENCY_LABELS.get(code, code)
    return found


def _dup_more_warning(n: int) -> str:
    return (f"⚠ {n} more row(s) became identical after formatting was "
            f"standardised — KEPT; check whether they are accidental copies")


def _dup_warning(n: int) -> str:
    return (f"⚠ {n} row(s) are exact copies of another row — KEPT, because identical rows are often genuine repeat "
            f"transactions. The audit trail lists which rows, and lets you remove them if they are accidental copies.")


def _shows_decimal_comma(df: pd.DataFrame, columns) -> bool:
    """Whether some column is written with a comma as decimal sign (12,50), which speaks for it in the other columns too."""
    for col in columns:
        texts = df[col].dropna().astype(str).str.strip().value_counts().head(200)
        read = [c for t in texts.index if (c := number_text.read_cell(t)) is not None]
        if len(read) >= 0.8 * len(texts) and read and number_text.read_column(texts.index).decimal == ",":
            return True
    return False


def _years_of(df: pd.DataFrame) -> frozenset:
    """The four-digit years written in date-like cells of the file (from at most 2,000 rows of each column)."""
    years = set()
    for col in df.columns:
        s = df[col].dropna()
        if pd.api.types.is_datetime64_any_dtype(s):
            years.update(int(y) for y in s.dt.year.unique())
        elif pd.api.types.is_object_dtype(s) or pd.api.types.is_string_dtype(s):
            head = s.head(2000).astype(str)
            head = head[head.str.contains(_DATE_LIKE, regex=True, na=False)]
            years.update(int(y) for t in head.unique() for y in _YEAR.findall(t))
    return frozenset(years)


_NUMBER_SAMPLE = 2000


def _convert_numbers(df_c, col, series, present, comma_elsewhere, log, find) -> bool:
    """Turns one text column into numbers, or says why it stays text. True when the column is settled either way."""
    n_present = int(present.sum())
    counts = series[present].value_counts()
    if len(counts) > 2 * _NUMBER_SAMPLE:            # free text is ruled out on a part; the decision itself always reads every value
        part = counts.index[:: max(1, len(counts) // _NUMBER_SAMPLE)]
        if sum(number_text.read_cell(t) is not None for t in part) < 0.5 * len(part):
            return False
    read = number_text.read_column(Counter({t: int(n) for t, n in counts.items()}), comma_elsewhere)
    cells = read.cells
    n_numbers = sum(int(counts[t]) for t in cells)
    percents = {t for t, c in cells.items() if c.percent}
    n_percent = sum(int(counts[t]) for t in percents)
    in_percent = n_percent > n_present * 0.4 and n_numbers >= n_percent * 0.8
    if not in_percent and n_numbers < n_present * 0.8:
        return False

    if reason := number_text.looks_like_codes(counts.index):
        find("codes", col, n_present, f"'{col}' stays text: it holds codes, not quantities ({reason})")
        log.append(f"✓ Kept '{col}' as text: its values are codes, not quantities ({reason})")
        return True
    decimal, unclear = read.decimal, set()
    if read.question == "mixed":                    # a few cells written the other way do not decide for all the others
        only = {d: {t for t, c in cells.items() if c.value(d) is None} for d in ".,"}
        weight = {d: sum(int(counts[t]) for t in only[d]) for d in ".,"}
        best = min(weight, key=weight.get)
        if weight[best] <= 0.05 * n_numbers and best == ".":
            decimal, unclear = best, only[best]
    if decimal is None or decimal == ",":
        words, more = {"list": ("may be lists of numbers (1,2) or decimals", "a list or a decimal comma"),
                       "mixed": ("use both 12.50 and 12,50", "two decimal signs"),
                       "decimal": ("can be thousands (1,200) or decimals (1.2)", "thousands or decimals")
                       }.get(read.question, ("are written with a comma as decimal sign (12,50)", "a decimal comma"))
        find("decimal_sign", col, n_present, f"'{col}' stays text: its numbers {words}", True)
        log.append(f"⚠ '{col}' was left as text: its numbers {words} — not converted, because a wrong reading changes them ({more})")
        return True
    named = sorted(c for c in read.currencies if c)
    if len(named) > 1:
        # ₹1,000 + $1,000 is not 2,000 of anything. Leave the column
        # as text so nothing can sum it, and say why.
        shown = ", ".join(_CURRENCY_LABELS.get(c, c) if c != "$" or "USD" not in named else "$" for c in named)
        log.append(f"⚠ '{col}' mixes currencies ({shown}) — left as text so "
                   f"different currencies are never added together; split or convert it first")
        find("currencies", col, n_present, f"'{col}' holds several currencies, so it stays text and is not added up", True)
        return True

    if percents and in_percent:                     # 0.15 beside 5% and 10% may be 15%
        unclear |= {t for t, c in cells.items() if not c.percent and 0 < abs(c.value(decimal) or 1) < 1}
    elif percents:                                  # a few percentages among plain numbers
        unclear |= percents
    values = {t: float(c.value(decimal)) for t, c in cells.items() if t not in unclear}
    n_read = sum(int(counts[t]) for t in values)
    if n_read < n_present * (0.8 if not in_percent else 0.5):
        find("percent_or_number", col, n_present, f"'{col}' mixes percentages and plain numbers, so it stays text", True)
        log.append(f"⚠ '{col}' mixes percentages and plain numbers — left as text")
        return True
    parsed = pd.to_numeric(series.map(values), errors="coerce").where(present)
    original = df_c[col].copy()
    dash = series.isin(["-", "\u2013", "\u2014"]) & original.notna()
    df_c[col] = parsed
    if in_percent:
        log.append(f"✓ Converted percentages in '{col}' to numbers in percent points (5% → 5)")
    else:
        log.append(f"✓ Parsed {'currency' if named else 'numeric'} values in '{col}'"
                   + (": 1,200 was read as twelve hundred" if read.note == "thousands" else ""))
    if named and read.currencies[""]:
        find("no_currency", col, read.currencies[""], f"{read.currencies['']:,} number(s) in '{col}' have no currency beside them, the others have {named[0]}")
    unsure = series.isin(unclear) & present
    side = _keep_unparsed(df_c, col, original, parsed, present | dash, "numbers", log, unsure | dash)
    if unsure.any():
        find("number_reading", col, unsure.sum(), f"{int(unsure.sum()):,} number(s) in '{col}' can be read in two ways: blank, with the text in '{side}'", True, unsure)
    if dash.any():
        find("dash", col, dash.sum(), f"{int(dash.sum()):,} cell(s) in '{col}' hold only a dash, which can mean zero or missing: blank, with the text in '{side}'", True, dash)
    left = present & parsed.isna() & ~unsure
    if left.any():
        find("unread_text", col, left.sum(), f"{int(left.sum()):,} text(s) in '{col}' are not numbers: blank, with the text in '{side}'", False, left)
    return True


def _may_say_total(s: pd.Series) -> np.ndarray:
    return s.astype(str).str.contains(total_rows.SAYS_TOTAL, na=False).to_numpy(dtype=bool)


def _as_written(s: pd.Series) -> pd.Series:
    """Whole numbers without “.0”, as the label of a total writes them. Other columns name no group."""
    if not pd.api.types.is_numeric_dtype(s):
        return pd.Series(None, index=s.index, dtype=object).where(s.isna(), "?")
    return s.map(lambda v: None if pd.isna(v) else str(int(v)) if float(v).is_integer() else "?").astype(object)


def _total_rows(df: pd.DataFrame):
    """-> (rows that are a total, rows that only have the label, how many of the first do not add up)."""
    totals, unsure = pd.Series(False, index=df.index), pd.Series(False, index=df.index)
    side = [bool(re.fullmatch(r".+_original(_\d+)?", str(c))) for c in df.columns]
    # The texts of each column. “2024 Total” in a column of years is not in it any more, but beside it.
    texts = {}
    for j in range(df.shape[1]):
        h = df.iloc[:, j]
        if pd.api.types.is_numeric_dtype(h) or pd.api.types.is_datetime64_any_dtype(h):
            beside = next((df.iloc[:, k] for k in range(df.shape[1]) if side[k] and str(df.columns[k]).startswith(f"{df.columns[j]}_original")), None)
            if beside is None or not _may_say_total(beside).any():
                continue
            h = _as_written(h).where(h.notna(), beside)
        if not side[j]:
            texts[j] = h
    asked = np.zeros(len(df), dtype=bool)
    for h in texts.values():
        asked |= _may_say_total(h)
    if not asked.any():
        return totals, unsure, 0
    texts = {j: [None if pd.isna(v) else str(v) for v in h] for j, h in texts.items()}
    blank = df.isna().to_numpy()
    text = lambda i, j: texts[j][i] if j in texts else None if blank[i, j] else "?"
    line = lambda i: [None if side[j] else text(i, j) for j in range(df.shape[1])]
    labels = {int(i): c for i in np.flatnonzero(asked) if (c := total_rows.label_column(line(i), line(i - 1) if i else ())) is not None}
    if not labels:
        return totals, unsure, 0
    has_label = np.zeros(len(df), dtype=bool)
    has_label[list(labels)] = True
    number = [j for j in range(df.shape[1]) if pd.api.types.is_numeric_dtype(df.iloc[:, j]) and not pd.api.types.is_bool_dtype(df.iloc[:, j])]
    grid = np.column_stack([df.iloc[:, j].to_numpy(dtype=float, na_value=np.nan) for j in number]) if number else np.zeros((len(df), 0))
    running = np.vstack([np.zeros(grid.shape[1]), np.cumsum(np.nan_to_num(grid), axis=0)])
    share = [0.0 if side[j] else float(df.iloc[:, j].notna().to_numpy()[~has_label].mean()) if (~has_label).any() else 0.0 for j in range(df.shape[1])]
    taken, start, gone, not_adding = np.zeros(grid.shape[1]), 0, 0, 0
    known = {}
    for i, label in labels.items():
        rows = total_rows.Rows(df.shape[1], share)
        rows.rows, rows.part_rows = int(i) - gone, int(i) - start
        for k, j in enumerate(number):
            rows.all[j], rows.part[j] = running[i, k] - taken[k], running[i, k] - running[start, k]
        numbers = {j: float(grid[i, k]) for k, j in enumerate(number) if not np.isnan(grid[i, k])}
        filled = {j for j in range(label, df.shape[1]) if text(i, j) is not None and not side[j]}
        strict, name = total_rows.is_label(text(i, label)), total_rows.name_in(text(i, label))
        group = None if strict or name in total_rows.OF_ALL else total_rows.rows_of(name, i, label, df.shape[1], text, known)
        group = group and [{j: float(x) for j, x in zip(number, grid[k]) if not np.isnan(x)} for k in group]
        verdict = rows.judge(numbers, filled, label, i == len(df) - 1, name, strict, group)
        if verdict.is_total:
            totals.iloc[i], known[i] = True, label
            taken, start, gone = taken + np.nan_to_num(grid[i]), int(i) + 1, gone + 1
            not_adding += not verdict.adds_up
        elif verdict.doubt:
            unsure.iloc[i] = True
    return totals, unsure, not_adding


def rule_based_clean(raw_df: pd.DataFrame, drop_exact_duplicates: bool = False,
                     na_policy: str = "legacy") -> tuple[pd.DataFrame, list[str]]:
    """
    Apply deterministic cleaning steps in sequence.
    Returns (cleaned_df, log_of_actions).

    na_policy: "legacy" (the default) is the original behaviour, unchanged: the strings "na" / "none" (any case) are
    sentinel nulls everywhere. "safe" is what the app asks for (cache_layer.cached_rule_clean): they are blanked only
    in a column where they are a missing-value marker (the other values are numbers or dates), and kept, with a log
    line, where they are real values such as North America in a TERRITORY column. See missing_tokens.py. The
    unambiguous sentinels ("N/A", "null", "--", ...) are blanked under both policies.

    drop_exact_duplicates: identical rows are KEPT by default and only
    reported. In transaction data, two identical rows are often two real
    sales (same product, quantity and price on the same day); deleting
    them silently removed ~30% of a hotel-bookings file and cut revenue in
    review tests. Pass True only when the user has confirmed the copies are
    accidental. Rows that repeat a unique record ID with other content are
    reported too, never joined: a paid and an unpaid line of one invoice are not one row.
    """
    check_policy(na_policy)
    safe_na = na_policy == "safe"
    df_c = raw_df.copy()
    log  = []
    found: list[Finding] = list(findings.of(raw_df))

    # Guard against a header-only or otherwise empty upload — every step
    # below assumes at least one row exists (starting with df_c.iloc[0]),
    # so skip cleaning entirely rather than crash with an IndexError.
    if len(df_c) == 0:
        log.append("⚠ Dataset has no data rows — skipped cleaning steps")
        return df_c, log

    # "safe" NA policy: what the reader already decided (a marker "NA" it blanked) goes first in the log, and the
    # per-column decision "are 'na' / 'none' markers here, or real values?" is made once per column, lazily.
    if safe_na:
        log.extend(raw_df.attrs.get("reader_notes", []))   # structure repairs made while reading (stage0_bridge.py)
        log.extend(raw_df.attrs.get("na_notes", []))
    _ambiguous_are_markers: dict = {}

    def _tokens_are_markers(col) -> bool:
        if not safe_na:
            return True                                   # legacy: "na" / "none" are always sentinels
        decided = _ambiguous_are_markers.get(col)
        if decided is None:
            s = df_c[col]
            lowered = s[s.notna()].astype(str).str.strip().str.lower()
            # no ambiguous token in the column: the answer does not matter, and the legacy sentinel set applies
            decided = (not lowered.isin(AMBIGUOUS_TOKENS).any()) or ambiguous_is_marker(s)
            _ambiguous_are_markers[col] = decided
        return decided

    # ── 1. Promote row 0 to header if columns look auto-generated ─────────────
    first_row = df_c.iloc[0]
    cols_are_integers = all(str(c).strip().lstrip("-").isdigit() for c in df_c.columns)
    cols_are_unnamed  = all(str(c).startswith("Unnamed") for c in df_c.columns)
    row0_looks_like_header = (
        first_row.apply(
            lambda v: isinstance(v, str)
            and not str(v).replace(".", "", 1).replace("-", "", 1).isdigit()
        ).sum()
        >= len(df_c.columns) * 0.6
    )
    row_offset = 0                       # raw row labels -> the cleaned table's rows (audit_ledger.py reads attrs["source_rows"])
    if (cols_are_integers or cols_are_unnamed) and row0_looks_like_header:
        df_c.columns = clean_names(df_c.iloc[0])
        df_c = df_c.iloc[1:].reset_index(drop=True)
        row_offset = 1
        log.append("✓ Promoted row 0 to column headers")

    # ── 2. Normalise column names ──────────────────────────────────────────────
    original_cols = df_c.columns.tolist()
    df_c.columns = clean_names(df_c.columns)
    if df_c.columns.tolist() != original_cols:
        log.append("✓ Normalised column names (lowercase + underscores)")
    renamed = [n for n, o in zip(df_c.columns, original_cols) if n != str(o).strip().lower().replace(" ", "_")]
    if renamed:
        log.append(f"⚠ Several columns had the same name, so a number was added: {', '.join(repr(c) for c in renamed)}")

    def _rows(mask) -> tuple:
        return tuple(int(i) + row_offset for i in df_c.index[mask.to_numpy(dtype=bool)]) if pd.api.types.is_integer_dtype(df_c.index) else ()

    def _find(rule, col, count, words, waits=False, mask=None):
        found.append(Finding(rule, FOUND, str(col), int(count), words, waits, _rows(mask) if mask is not None else ()))

    # ── 2b. Force identifier-like columns to string, before anything below
    #        gets a chance to treat them as a continuous quantity ────────────
    # A postal/zip code, phone number, or account number is a LABEL, not a
    # measurement — averaging or median-filling one is meaningless (a
    # median zip code is not a real place). This has to run BEFORE the
    # numeric-conversion pass in step 5 and the median-fill in step 8, or
    # pandas' own read_csv dtype inference (which already turned an
    # all-digit zip column into int64 before this function ever saw it)
    # silently routes it into "just another number" for the rest of the
    # pipeline. Once cast to string here, it falls through to the ordinary
    # categorical 'Unknown' fill in step 8 like any other text column.
    id_col_pattern = re.compile(
        r"(^|_)(id|zip(code)?|post(al)?code|pin\s*code|phone|fax|ssn|ein"
        r"|account_?(no|num|number)|acct_?(no|num)|sku|isbn|upc|barcode)(_|$)",
        re.IGNORECASE,
    )
    id_like_cols = {col for col in df_c.columns if id_col_pattern.search(col)}
    for col in id_like_cols:
        if pd.api.types.is_numeric_dtype(df_c[col]):
            df_c[col] = df_c[col].apply(lambda v: str(int(v)) if pd.notna(v) and float(v).is_integer() else (str(v) if pd.notna(v) else v))
            log.append(f"✓ Treated '{col}' as an identifier (not a quantity) — kept as text so it won't be averaged or median-filled")

    # ── 3. Drop fully empty columns and rows ───────────────────────────────────
    before_cols = df_c.shape[1]
    df_c.dropna(axis=1, how="all", inplace=True)
    if df_c.shape[1] < before_cols:
        log.append(f"✓ Dropped {before_cols - df_c.shape[1]} fully-empty column(s)")

    before_rows = df_c.shape[0]
    df_c.dropna(axis=0, how="all", inplace=True)
    if df_c.shape[0] < before_rows:
        log.append(f"✓ Dropped {before_rows - df_c.shape[0]} fully-empty row(s)")

    # ── 4. Exact duplicate rows: reported, removed only on request ────────────
    n_dupes = int(df_c.duplicated().sum())
    if n_dupes and drop_exact_duplicates:
        df_c.drop_duplicates(inplace=True)
        log.append(f"✓ Removed {n_dupes} exact duplicate row(s), as requested")
    elif n_dupes:
        log.append(_dup_warning(n_dupes))

    # ── 5. Per-column type cleaning ───────────────────────────────────────────
    def _is_string_col(series):
        return (
            pd.api.types.is_object_dtype(series)
            or pd.api.types.is_string_dtype(series)
        )

    text_cols = [c for c in df_c.columns if _is_string_col(df_c[c]) and c not in id_like_cols]
    comma_elsewhere = bool(raw_df.attrs.get("semicolons")) or _shows_decimal_comma(df_c, text_cols)
    years = _years_of(df_c)
    columns_read = list(df_c.columns)
    for col in columns_read:
        if not _is_string_col(df_c[col]):
            continue
        if col in id_like_cols:
            # Already handled in step 2b — skip the numeric-family
            # detectors below entirely, or e.g. an all-digit zip code
            # would get re-flagged as a number and averaged.
            continue

        series = df_c[col].astype(str).str.strip()
        # pandas 3 keeps a real missing value as NaN under astype(str) instead
        # of the text "nan", so the sentinel check alone no longer excludes it.
        # A blank must not count as a present value, or a column with more than
        # 20% blanks could never reach the 80% parse threshold below.
        sentinels = _SENTINELS if _tokens_are_markers(col) else _UNAMBIGUOUS_SENTINELS
        present = df_c[col].notna() & ~series.str.lower().isin(sentinels)
        n_present = int(present.sum())
        if n_present == 0:
            continue

        # 5a. Numbers, money and percentages in one pass (number_text.py): signs and codes (₹, Rs., INR, $, USD...), groups of
        #     thousands or lakh, "(1,200.00)", 5%, 1.2 lakh. A column converts when at least 80% of its non-blank values are
        #     numbers and there is one way to read them. With two ways, or with several currencies, it stays text.
        if _convert_numbers(df_c, col, series, present, comma_elsewhere, log, _find):
            continue

        # 5c. Dates — mixed formats in one column ("2026-03-05",
        #     "05 Mar 2026", "2026/03/05") are normal in merged exports.
        #     Only attempted when most values LOOK like dates, so free text
        #     and codes are never coerced.
        looks_like_date = series[present].str.contains(_DATE_LIKE, regex=True, na=False)
        if looks_like_date.sum() >= n_present * 0.6:
            parsed_date, date_note, ambiguous_dates, _ = _parse_dates_ex(series, years)
            unsure = present & ambiguous_dates
            if parsed_date[present].notna().sum() >= n_present * 0.8:
                original = df_c[col].copy()
                df_c[col] = parsed_date.where(present)
                log.append(f"✓ Parsed dates in '{col}'" + (f": {date_note}" if date_note else ""))
                side = _keep_unparsed(df_c, col, original, parsed_date, present, "valid dates", log, ambiguous_dates)
                if unsure.any():
                    _find("date_reading", col, unsure.sum(), f"{int(unsure.sum()):,} date(s) in '{col}' can be read in two ways: blank, with the text in '{side}'", True, unsure)
                left = present & parsed_date.isna() & ~unsure
                if left.any():
                    _find("unread_text", col, left.sum(), f"{int(left.sum()):,} text(s) in '{col}' are not dates: blank, with the text in '{side}'", False, left)
                continue
            if date_note.startswith("mixes"):
                log.append(f"⚠ '{col}' {date_note}")
                _find("date_order", col, n_present, f"'{col}' mixes dates with the day first and with the month first, so it stays text", True)
                continue
            if unsure.any():
                log.append(f"⚠ '{col}' looks like dates but was left as text: {date_note}")
                _find("date_order", col, unsure.sum(), f"'{col}' can be read in two ways as dates, so it stays text", True, unsure)
                continue

    # ── 6. Strip whitespace from remaining strings (preserve real NaN) ─────────
    for col in df_c.columns:
        if _is_string_col(df_c[col]):
            mask = df_c[col].notna()
            df_c.loc[mask, col] = df_c.loc[mask, col].astype(str).str.strip()

    # ── 7. Replace sentinel nulls ─────────────────────────────────────────────
    sentinel_strings = {"nan", "none", "null", "n/a", "na", "--", "-", ""}
    sentinel_numbers = [-999, -9999, 999999, 9999999]

    for col in df_c.columns:
        if col not in columns_read:                      # a side column holds the text as it was
            continue
        if _is_string_col(df_c[col]):
            lower = df_c[col].str.lower().str.strip()
            if _tokens_are_markers(col):
                mask = lower.isin(sentinel_strings)
            else:
                mask = lower.isin(sentinel_strings - AMBIGUOUS_TOKENS)
                tokens = df_c[col][lower.isin(AMBIGUOUS_TOKENS)].str.strip().value_counts()
                for token in sorted(tokens.index):
                    log.append(kept_note(col, token, int(tokens[token])))
            exact_nan = df_c[col].str.strip() == "Nan"        # a province of Thailand. A missing number is written "NaN" or "nan"
            if exact_nan.any() and lower[~lower.isin(sentinel_strings) & df_c[col].notna()].size:
                mask = mask & ~exact_nan
                log.append(kept_note(col, "Nan", int(exact_nan.sum())))
            if mask.any():
                _find("placeholder", col, mask.sum(), f"{int(mask.sum()):,} placeholder(s) such as N/A or - in '{col}' were read as blank", False, mask)
                df_c.loc[mask, col] = np.nan
                log.append(f"✓ Replaced {mask.sum()} sentinel string null(s) in '{col}'")
        elif pd.api.types.is_numeric_dtype(df_c[col]):
            mask = df_c[col].isin(sentinel_numbers)
            if mask.any():
                seen = ", ".join(f"{int(v)}" for v in sorted(df_c.loc[mask, col].unique()))
                _find("placeholder_number", col, mask.sum(), f"{int(mask.sum()):,} value(s) in '{col}' may stand for “missing” ({seen}): kept as numbers", True, mask)
                log.append(f"⚠ '{col}' has {int(mask.sum())} value(s) that may stand for \"missing\" ({seen}) — KEPT, because they can be real numbers")

    # ── 8. Total / summary rows ───────────────────────────────────────────────
    # A "TOTAL" or "Grand Total" line is not a record: left in, it doubles every sum and adds one to every count. But a
    # supplier can have that name, so the label alone is not enough: the numbers must be the sums of the rows above it
    # (total_rows.py says exactly when). A row that only has the label stays, and the user is told.
    totals, unsure_totals, not_adding = _total_rows(df_c)
    if unsure_totals.any():
        n = int(unsure_totals.sum())
        _find("total_label", df_c.columns[0], n, f"{n:,} row(s) are called “Total” but are not the sum of the rows above: kept as data", True, unsure_totals)
        log.append(f"⚠ {n} row(s) are called \"Total\" but are not the sum of the rows above — KEPT as data; check them")
    if totals.any():
        n = int(totals.sum())
        _find("total_row", df_c.columns[0], n, f"{n:,} total row(s) set aside, so they are not counted as data", False, totals)
        df_c = df_c[~totals]
        log.append(f"✓ Excluded {n} total/summary row(s) so they aren't counted as data"
                   + (f" (⚠ {not_adding} of them is not the exact sum of the rows above)" if not_adding else ""))

    # ── 9. Merge spelling variants of the same category ───────────────────────
    for col in df_c.columns:
        if col in id_like_cols or not _is_string_col(df_c[col]):
            continue
        merged = _merge_category_variants(df_c[col])
        if merged is not None:
            before_merge = df_c[col]
            df_c[col], examples = merged
            moved = before_merge.notna() & (before_merge != df_c[col])
            _find("spelling", col, moved.sum(), f"{int(moved.sum()):,} value(s) in '{col}' got the usual spelling", False, moved)
            log.append(f"✓ Merged spelling variants in '{col}': {examples}")

    # ── 10. Duplicates, again, now that values are normalised ─────────────────
    # Same rule as step 4: reported, removed only when requested.
    if drop_exact_duplicates:
        before_rows = df_c.shape[0]
        df_c = df_c.drop_duplicates()
        if df_c.shape[0] < before_rows:
            log.append(f"✓ Removed {before_rows - df_c.shape[0]} duplicate row(s) that only differed in formatting")
    else:
        n_after = int(df_c.duplicated().sum())
        if n_after > n_dupes:
            log.append(_dup_more_warning(n_after - n_dupes))

    if n_same := int(df_c.duplicated().sum()):
        _find("exact_copies", "", n_same, f"{n_same:,} row(s) are exact copies of another row: kept", True, df_c.duplicated())

    # Rows that repeat a unique record ID with other content are reported, never joined: one line of an invoice can be paid
    # and the other not. Must look like a per-record ID (mostly distinct); a shared key such as employee_id repeats by design.
    for col in id_like_cols:
        if col not in df_c.columns:
            continue
        ids = df_c[col]
        n_ids, n_different = int(ids.notna().sum()), int(ids.nunique(dropna=True))
        if n_different < 2 or (n_different < 0.75 * n_ids and n_ids - n_different > 1):
            continue
        again = ids.notna() & ids.duplicated(keep=False)
        again &= ~df_c.duplicated(keep=False)
        if again.any():
            n = int(ids[again].nunique())
            _find("same_key", col, n, f"{n:,} value(s) of '{col}' stand on more than one row with other content: all rows kept", True, again)
            log.append(f"⚠ {n} value(s) of '{col}' stand on more than one row, and the rows differ — all KEPT; check whether they are one record")

    # ── 11. Missing values are reported, never invented ───────────────────────
    # Earlier versions filled blank numbers with the column median and blank
    # text with 'Unknown' on EVERY query. That fabricated values the user
    # never wrote, changed averages and counts, and made questions like
    # "how many invoices have no payment date?" impossible to answer. Blanks
    # now stay blank: pandas sums, means and counts skip them, and the log
    # says exactly where they are. (The opt-in Data Quality Agent can still
    # propose an imputation the user explicitly accepts.)
    side_cols = {c for c in df_c.columns if re.fullmatch(r".+_original(_\d+)?", str(c))
                 and str(c).rsplit("_original", 1)[0] in df_c.columns}
    for col in df_c.columns:
        if col in side_cols:
            continue  # blank by design: only filled where a value couldn't be converted
        null_count = int(df_c[col].isnull().sum())
        if null_count:
            log.append(f"⚠ '{col}' has {null_count} missing value(s) — left blank (calculations skip them; nothing was filled in)")

    try:                                 # which raw row each remaining row came from (the audit trail needs it; nothing else does)
        _src = (pd.Index(df_c.index).to_numpy() + row_offset) if pd.api.types.is_integer_dtype(df_c.index) else None
    except Exception:  # noqa: BLE001
        _src = None
    df_c = df_c.reset_index(drop=True)
    if _src is not None and len(_src) == len(df_c):
        from data_cleaning.row_trace import SourceRows
        df_c.attrs["source_rows"] = SourceRows(_src)
        if row_offset:
            df_c.attrs["header_promoted"] = True
    df_c.attrs["findings"] = findings.Findings(found)
    if not log:
        log.append("✓ No issues detected — dataset looks clean")
    return df_c, log
