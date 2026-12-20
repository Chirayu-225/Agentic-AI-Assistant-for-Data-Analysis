"""
test_date_display.py - a date with no time of day is shown as 2024-11-01 in every result table; real times are kept.

Run from the "AST 2.0" folder:   python -m tests.analysis.test_date_display     (no model, no network)
"""
import datetime as dt

import pandas as pd

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    from analysis import analysis_service, multi_table_service, profile_service
    from data_cleaning import cleaning_agent
    from ingestion.date_display import plain_date, show_plain_dates

    df = pd.DataFrame({
        "day": pd.to_datetime(["2024-11-01", None, "2024-11-03"]),
        "moment": pd.to_datetime(["2024-11-01 00:00", "2024-11-02 14:30", None]),
        "py_date": [dt.date(2024, 11, 1), dt.date(2024, 11, 2), None],
        "objects": pd.Series([pd.Timestamp("2024-11-01"), None, pd.Timestamp("2024-11-02")], dtype=object),
        "text": ["2024-11-01", "x", None],
        "n": [1, 2, 3],
    })
    before = df.copy(deep=True)
    readers = {
        "question result": lambda d: analysis_service._dataframe_to_records(d)[0],
        "join result": lambda d: multi_table_service._records(d)[0],
        "profile preview": profile_service._records,
        "agent preview": cleaning_agent._records,
    }
    for name, read in readers.items():
        rows = read(df)
        check(f"{name}: a date-only column shows 2024-11-01", [r["day"] for r in rows] == ["2024-11-01", None, "2024-11-03"],
              [r["day"] for r in rows])
        check(f"{name}: a column with a real time keeps every time",
              [r["moment"] for r in rows] == ["2024-11-01T00:00:00", "2024-11-02T14:30:00", None], [r["moment"] for r in rows])
        check(f"{name}: dates held as objects are shown the same way",
              rows[0]["objects"] == "2024-11-01" and rows[0]["py_date"] == "2024-11-01", rows[0])
        check(f"{name}: text and numbers are untouched", rows[0]["text"] == "2024-11-01" and rows[0]["n"] == 1, rows[0])
    check("the table itself is not changed", df.equals(before) and str(df["day"].dtype) == str(before["day"].dtype))

    many = pd.DataFrame({"t": pd.to_datetime(["2024-11-01 00:00"] * 5 + ["2024-11-02 09:15"])})
    rows, _, cut = analysis_service._dataframe_to_records(many, max_rows=3)
    check("a time below the rows shown still counts: the column keeps its times", cut and rows[0]["t"] == "2024-11-01T00:00:00", rows)

    grouped = pd.Series([1, 2], index=pd.to_datetime(["2024-11-01", "2024-11-02"]), name="n")
    shaped = analysis_service._shape_result(grouped)
    check("a date index becomes a plain date column", list(shaped["resultData"][0].values())[0] == "2024-11-01", shaped)
    check("a single date", analysis_service._shape_result(pd.Timestamp("2024-11-01"))["resultData"] == "2024-11-01")
    check("a single date with a time", analysis_service._shape_result(pd.Timestamp("2024-11-01 08:00"))["resultData"] == "2024-11-01T08:00:00")
    zoned = pd.DataFrame({"z": pd.to_datetime(["2024-11-01", "2024-11-02"]).tz_localize("Asia/Kolkata")})
    check("dates with a time zone", show_plain_dates(zoned)["z"].tolist() == ["2024-11-01", "2024-11-02"])
    check("blank and non-date values pass through", plain_date(None) is None and plain_date("x") == "x" and plain_date(5) == 5)
    empty = pd.DataFrame({"d": pd.to_datetime([None, None])})
    check("an empty date column is left alone", multi_table_service._records(empty)[0] == [{"d": None}, {"d": None}])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
