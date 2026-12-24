"""
test_date_text.py - date text in common export formats is read value by value and never stops the cleaning step.

The bug this locks in: pandas 3 reads a date written without a year ("May-25") as year 1 (0001-05-25). The cleaner could not
store that in its date column and stopped with an AssertionError; older pandas had filled in the current year, which was a
guess too. Now (data_cleaning/date_text.py):
  * each of "May-25", "Jul 2025", "2025-07", "07/2025", "2025-07-15", "15/07/2025", "July 15, 2025" is read correctly
  * mixed formats in one column are read value by value
  * "May-25" is May 2025 only when the column's other values are written as month and year; otherwise it is reported
    as ambiguous in plain words and left blank, with the original text kept
  * a value that is not a date is counted in the report and kept; an empty column does nothing; nothing raises
No LLM, no network. Run: python -m tests.data_cleaning.test_date_text
"""
import sys

import pandas as pd

from data_cleaning.agent_verify import _parse_datetimes
from data_cleaning.cleaning import _parse_dates, rule_based_clean
from data_cleaning.date_text import classify, read_dates

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:300]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def days(series):
    return [None if pd.isna(v) else str(v)[:10] for v in series]


def clean(values, name="when"):
    """The whole cleaning step on a small table (an id column rides along so the table is never empty)."""
    df = pd.DataFrame({"id": range(len(values)), name: values})
    out, log = rule_based_clean(df)[:2]
    return out, log


def main():
    print("== each format, on its own ==")
    one = {"2025-07-15": "2025-07-15", "2025/07/15": "2025-07-15", "2025-07": "2025-07-01", "07/2025": "2025-07-01", "Jul 2025": "2025-07-01",
           "July 2025": "2025-07-01", "Jul-2025": "2025-07-01", "July 15, 2025": "2025-07-15", "Jul 15 2025": "2025-07-15", "15 Jul 2025": "2025-07-15",
           "15-Jul-25": "2025-07-15", "15/07/2025": "2025-07-15", "2025-07-15 10:30:00": "2025-07-15", "July 15, 2025 3:45 PM": "2025-07-15",
           "2026-03-05T10:00:00Z": "2026-03-05"}
    for text, want in one.items():
        # a second value written the same way keeps the column honest (a lone numeric date is "every date ambiguous")
        got = days(_parse_dates(pd.Series([text, text]))[0])
        check(f"'{text}' -> {want}", got == [want, want], got)
    check("'15/07/2025' is day-first because 15 cannot be a month", "day-first" in _parse_dates(pd.Series(["15/07/2025", "01/02/2026"]))[1])
    check("a time is kept", str(_parse_dates(pd.Series(["July 15, 2025 3:45 PM"]))[0].iloc[0]) == "2025-07-15 15:45:00")
    check("'12:30 AM' is half past midnight", str(read_dates(pd.Series(["Jul 15 2025 12:30 AM"])).values.iloc[0]) == "2025-07-15 00:30:00")

    print("\n== May-25: a month and year, or a day? ==")
    for label, col, want, why in [
            ("with 'Jul 2025' beside it", ["May-25", "Jul 2025", "Jun 2025"], ["2025-05-01", "2025-07-01", "2025-06-01"], "written as month and year"),
            ("with '2025-07' beside it", ["May-25", "2025-07", "2025-08"], ["2025-05-01", "2025-07-01", "2025-08-01"], "written as month and year"),
            ("a run of months with the same number", ["Jan-25", "Feb-25", "Mar-25", "Apr-25"], ["2025-01-01", "2025-02-01", "2025-03-01", "2025-04-01"], "share the same"),
            ("months over two years", ["Nov-25", "Dec-25", "Jan-26", "Feb-26", "Mar-26"], ["2025-11-01", "2025-12-01", "2026-01-01", "2026-02-01", "2026-03-01"], "share the same")]:
        r = read_dates(pd.Series(col))
        check(f"read as month and year: {label}", days(r.values) == want and not r.ambiguous.any(), (days(r.values), r.note))
        check(f"... and the report says why: {label}", why in r.note and "month and year" in r.note, r.note)
    for label, col in [("only full dates beside it", ["May-25", "2025-07-15", "2025-07-16"]), ("alone", ["May-25"]), ("one month, different numbers", ["Jan-26", "Jan-27", "Jan-28"]),
                       ("different months, different numbers", ["Jan-05", "Feb-17", "Mar-22"])]:
        r = read_dates(pd.Series(col))
        first = r.values.iloc[0]
        check(f"NOT guessed: {label}", pd.isna(first) and bool(r.ambiguous.iloc[0]), (days(r.values), r.note))
        check(f"... reported in plain words: {label}", "could be a month and year or a day of the month" in r.note and "not guessed" in r.note and col[0] in r.note, r.note)
        check(f"... never counted as unreadable: {label}", not r.unreadable.iloc[0])
    # A number above 31 is a year, but of which century? The accepted design (section 11) reads it only when the file shows it.
    r = read_dates(pd.Series(["May-45", "Jun-45"]), {2041})
    check("read as month and year: a number above 31 can only be a year", days(r.values) == ["2045-05-01", "2045-06-01"] and not r.ambiguous.any(), (days(r.values), r.note))
    check("... and the report says why: a number above 31 can only be a year", "above 31" in r.note and "month and year" in r.note, r.note)
    r = read_dates(pd.Series(["May-45", "Jun-45"]), {1951, 1938})
    check("... in a file from the last century it is 1945", days(r.values) == ["1945-05-01", "1945-06-01"], days(r.values))
    r = read_dates(pd.Series(["May-45", "Jun-45"]))
    check("... and with nothing to show the century it is not guessed", r.values.isna().all() and r.ambiguous.all() and not r.unreadable.any(), r.note)
    check("the dates beside an ambiguous value are still read", days(read_dates(pd.Series(["May-25", "2025-07-15"])).values)[1] == "2025-07-15")

    print("\n== mixed formats in one column ==")
    mixed = ["May-25", "Jul 2025", "2025-07-15", "15/07/2025", "July 15, 2025", "2025-07", "07/2025", "Jun 2025"]
    out, log = clean(mixed)
    check("cleaning does not stop", out["when"].dtype.kind == "M", out["when"].dtype)
    check("every value read with its own format", days(out["when"]) == ["2025-05-01", "2025-07-01", "2025-07-15", "2025-07-15", "2025-07-15", "2025-07-01", "2025-07-01", "2025-06-01"], days(out["when"]))
    check("the report says what was done, in words", any("Parsed dates in 'when'" in l and "May-25" in l and "month and year" in l for l in log), log)
    check("no side column when everything was read", "when_original" not in out.columns)
    seq = [f"{m}-25" for m in ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")]
    out, log = clean(seq, "month")
    check("a whole column of Mon-YY (Excel's own month format) becomes dates", days(out["month"]) == [f"2025-{i:02d}-01" for i in range(1, 13)], days(out["month"]))
    check("the same through the old entry point (no crash on Mon-YY)", days(_parse_dates(pd.Series(seq + ["2025-07-15"]))[0])[:2] == ["2025-01-01", "2025-02-01"])

    print("\n== ambiguous value in the cleaning report ==")
    out, log = clean(["May-25", "2025-07-15", "2025-07-16", "2025-07-17", "2025-07-18"])
    check("the ambiguous value is blank, the rest are dates", days(out["when"]) == [None, "2025-07-15", "2025-07-16", "2025-07-17", "2025-07-18"], days(out["when"]))
    check("its original text is kept beside it", list(out.get("when_original", pd.Series(dtype=object)).dropna()) == ["May-25"], out.columns.tolist())
    amb = [l for l in log if "ambiguous" in l]
    check("the report counts it as ambiguous, with the value, not as 'not a date'", len(amb) == 1 and "1 ambiguous value(s)" in amb[0] and "'May-25'" in amb[0] and "not guessed" in amb[0], log)
    check("... and does not also list it as an invalid date", not any("aren't valid dates" in l for l in log), log)

    print("\n== a value that is not a date ==")
    out, log = clean(["2025-07-15", "2025-07-16", "2025-07-17", "2025-07-18", "2025-07-19", "pending", "2025-07-21", "2025-07-22", "2025-07-23", "2025-07-24"])
    check("the other dates are read, the odd one is blank", days(out["when"])[5] is None and days(out["when"])[0] == "2025-07-15", days(out["when"]))
    check("it is counted in the report, with its text", any("1 value(s) in 'when' aren't valid dates" in l and "'pending'" in l for l in log), log)
    check("its text is kept", list(out["when_original"].dropna()) == ["pending"], out.columns.tolist())
    r = read_dates(pd.Series(["pending", "Mar 5", "2025", "13/13/2025", "31 Feb 2025", "0001-05-25", "2025-02-30"]))
    check("things that are not dates are unreadable, not invented (no year, a bare year, an impossible day, year 1)", bool(r.unreadable.all()) and r.values.isna().all(), (days(r.values), r.unreadable.tolist()))
    check("... and they are not called ambiguous", not r.ambiguous.any())
    check("a column of non-dates is left alone by the cleaner", clean(["pending", "n/a", "later", "soon"])[0]["when"].dtype.kind != "M")

    print("\n== empty and odd columns ==")
    r = read_dates(pd.Series([], dtype=object))
    check("an empty column reads as nothing, and does not raise", len(r.values) == 0 and r.note == "")
    out, note = _parse_dates(pd.Series([None, None, None]))
    check("a column of blanks gives blanks and no note", out.isna().all() and note == "", note)
    out, note = _parse_dates(pd.Series([None, "", "nan", " "]))
    check("blank text is not counted as unreadable", out.isna().all() and note == "", note)
    ok = True
    try:
        clean([None, None, None, None])
        clean(["", "", "", ""])
        clean(["May-25"] * 4)
        clean(["Jan-26", "Jan-27", "Jan-28", "Jan-29", "Jan-30", "Jan-31", "Jan-32"])
        clean(["9999-12-31", "0001-01-01", "2025-07-15", "2025-07-16", "2025-07-17"])
        clean(["2025-07-15", "May-25", "pending", None, "15/07/2025", "03/25/2026"])
    except Exception as e:                                                                  # noqa: BLE001
        ok = False
        print("   raised:", type(e).__name__, e)
    check("none of these odd columns raises", ok)
    out, log = clean(["Jan-26", "Jan-27", "Jan-28", "Jan-29", "Jan-30", "Jan-31", "Jan-32"])
    check("'Jan-32' can only be a year, so the column is January of 2026 ... 2032 (not year 0001, not days)",
          days(out["when"]) == [f"{y}-01-01" for y in range(2026, 2033)], days(out["when"]))
    check("... and the report names the reason", any("above 31" in l for l in log), log)
    out, log = clean(["Jan-26", "Jan-27", "Jan-28", "Jan-29", "Jan-30", "Jan-31"])
    check("without 'Jan-32' the same column is ambiguous (days 26-31 or years 2026-2031): not guessed, nothing becomes year 1",
          not out["when"].dtype.kind == "M" or out["when"].isna().all(), days(out["when"]))
    check("... and the report says so", any("ambiguous" in l or "left as text" in l for l in log), log)

    print("\n== day or month first is still decided for the whole column ==")
    out, log = clean(["05/03/2026", "25/03/2026", "Jul 2025", "2025-07-15"])
    check("05/03/2026 is 5 March, as 25/03/2026 shows the column is day-first", days(out["when"]) == ["2026-03-05", "2026-03-25", "2025-07-01", "2025-07-15"], days(out["when"]))
    check("both conventions in one column: left as text, as before", "mixes day-first and month-first" in _parse_dates(pd.Series(["25/03/2026", "03/25/2026"]))[1])

    print("\n== the check that compares a value before and after ==")
    p = _parse_datetimes(pd.Series(["May-25", "Mar 5", "Jul 2025", "2025-07-01", "07/2025"]))
    check("a date pandas gives no year to is no date at all (never 'the same date')", p.isna().tolist()[:2] == [True, True] and p.iloc[2] == p.iloc[3] == p.iloc[4], p.tolist())
    check("... and a column pandas cannot read does not raise", _parse_datetimes(pd.Series([object(), "x"])).isna().all())

    print("\n== the old crash, as it happened ==")
    df = pd.DataFrame({"id": range(6), "Order Date": ["2025-07-15", "2025-07-16", "May-25", "Jun-25", "2025-07-17", "2025-07-18"]})
    try:
        out, log = rule_based_clean(df)[:2]
        check("a table with 'May-25' beside ISO dates no longer stops the step", True)
        check("... two 'May-25'/'Jun-25' among four ISO dates are ambiguous (no month-and-year pattern), so the column stays text and says why",
              out["order_date"].dtype.kind != "M" and any("ambiguous" in l or "not guessed" in l for l in log), (out["order_date"].dtype, log))
    except AssertionError as e:
        check("a table with 'May-25' beside ISO dates no longer stops the step", False, repr(e))
    iso = [f"2025-07-{d:02d}" for d in range(1, 12)]
    out, log = clean(iso + ["May-25"])
    check("one 'May-25' among eleven ISO dates: the dates are read, 'May-25' is blank and reported", days(out["when"])[:11] == iso and days(out["when"])[11] is None
          and any("ambiguous" in l and "May-25" in l for l in log), log)
    check("classify: a value that is only a month name is not a date", classify("May")[0] == "unreadable" and classify("Mayday 25")[0] == "unreadable")

    print()
    if FAIL:
        print(f"DONE - {len(FAIL)} FAILURE(S): {FAIL}")
        sys.exit(1)
    print("DONE - all checks passed.")


if __name__ == "__main__":
    main()
