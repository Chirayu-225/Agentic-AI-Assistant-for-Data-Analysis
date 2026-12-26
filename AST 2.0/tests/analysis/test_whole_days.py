"""
test_whole_days.py - a date without a time means the whole day, in a column that also holds times of day.

Before, "between 1 and 31 March" ended at 00:00 on the 31st, "on 5 March" found only orders at midnight, and "after 5 March" began on
the 5th. Both computations read the plan in the same way, so the answers were called cross-checked.

Run from the "AST 2.0" folder:   python -m tests.analysis.test_whole_days
"""
from __future__ import annotations

import os
import sys
from datetime import date

os.environ.setdefault("AUDIT_LOG_DISABLED", "1")

import pandas as pd

from analysis import plan_verify, query_plan as qp
from metrics import definition, values

FAIL: list = []


def check(label, ok, detail=""):
    print(f"[{'OK' if ok else 'FAIL'}] {label}" + (f" - {detail}" if not ok else ""))
    if not ok:
        FAIL.append(label)


AT = ["2024-03-04 23:59:59", "2024-03-05 00:00:00", "2024-03-05 12:30:00", "2024-03-05 23:59:59.999", "2024-03-06 00:00:00", "2024-03-31 18:00:00", "2024-04-01 00:00:00", None]
TIMES = pd.DataFrame({"at": pd.to_datetime(pd.Series(AT), format="mixed"), "n": range(1, 9)})
DAYS = pd.DataFrame({"at": TIMES["at"].dt.normalize(), "n": TIMES["n"]})


def rows(op, value, table=TIMES) -> list:
    """The numbers of the rows that the SQL finds. A difference to the second computation stops the test."""
    plan = qp.validate_plan({"select": [{"column": "n"}], "filters": [{"column": "at", "op": op, "value": value}]}, table)
    done = qp.execute_plan(plan, table)
    verdict = plan_verify.verify(plan, table, done.frame)
    if verdict.status != "verified":
        return [verdict.status, *verdict.reasons]
    return done.frame["n"].tolist()


def refused(op, value) -> str:
    try:
        rows(op, value)
    except qp.PlanError as e:
        return str(e)
    return ""


def main() -> int:
    d = "2024-03-05"
    print("== a column with times ==")
    for op, value, want in (("=", d, [2, 3, 4]), ("!=", d, [1, 5, 6, 7]), ("<", d, [1]), ("<=", d, [1, 2, 3, 4]), (">", d, [5, 6, 7]), (">=", d, [2, 3, 4, 5, 6, 7]), ("between", [d, "2024-03-31"], [2, 3, 4, 5, 6]),
                            ("between", [d, d], [2, 3, 4]), ("in", [d, "2024-03-31"], [2, 3, 4, 6]), ("not_in", [d, "2024-03-31"], [1, 5, 7]), ("=", "5 March 2024", [2, 3, 4]), ("=", "2024-03-05T00:00:00", [2, 3, 4])):
        check(f"{op} {value}", rows(op, value) == want, rows(op, value))
    print("\n== a time that is written is used as it is ==")
    for op, value, want in (("<=", "2024-03-05 12:30", [1, 2, 3]), (">", "2024-03-05 12:30:00", [4, 5, 6, 7]), ("=", "2024-03-05 12:30", [3]), ("between", [d, "2024-03-05 12:30"], [2, 3]), ("in", ["2024-03-05 12:30", "2024-03-31"], [3, 6]),
                            ("<=", "2024-03-05 00:00", [1, 2])):
        check(f"{op} {value}", rows(op, value) == want, rows(op, value))
    print("\n== a column without times is read as before ==")
    for op, value, want in (("=", d, [2, 3, 4]), ("<=", d, [1, 2, 3, 4]), (">", d, [5, 6, 7]), ("between", [d, "2024-03-31"], [2, 3, 4, 5, 6])):
        check(f"{op} {value}", rows(op, value, DAYS) == want, rows(op, value, DAYS))
    plan = qp.validate_plan({"select": [{"column": "n"}], "filters": [{"column": "at", "op": "<=", "value": d}]}, DAYS)
    check("... with the same SQL", '"at" <= ?' in qp.compile_plan(plan, DAYS)[0])

    print("\n== a month is not a day ==")
    for op, value in (("=", "2024-03"), ("<=", "2024-03"), (">", "March 2024"), ("in", ["2024"]), ("between", ["2024-01", "2024-03"])):
        check(f"{op} {value} is refused, with a way to say it", "first and its last day" in refused(op, value), refused(op, value))
    check("“from March on” and “before March” begin with its first day", rows(">=", "2024-03") == [1, 2, 3, 4, 5, 6, 7] and rows("<", "2024-04") == [1, 2, 3, 4, 5, 6])

    print("\n== the two computations stay independent ==")
    plan = qp.validate_plan({"select": [{"column": "n"}], "filters": [{"column": "at", "op": "<=", "value": d}]}, TIMES)
    real = qp._day_sql
    qp._day_sql = lambda c, op, v: (f"{c} <= ?", [v])
    try:
        wrong = plan_verify.verify(plan, TIMES, qp.execute_plan(plan, TIMES).frame)
    finally:
        qp._day_sql = real
    check("the old reading in the SQL alone is found by the other one", wrong.status == "disagreement", wrong)
    check("the plan is saved with the date as it was meant", plan.to_dict()["filters"][0]["value"] == d, plan.to_dict())
    check("... and read again it is the same plan", qp.validate_plan(plan.to_dict(), TIMES) == plan)

    print("\n== metrics and what is remembered ==")
    check("a rule for rows finds the whole day", values.rows_where(TIMES, ("at", "=", d)).tolist() == [False, True, True, True, False, False, False, False])
    metric = definition.read({"calculation": {"agg": "count"}, "date": "at", "filters": [{"column": "at", "op": "between", "value": [d, "2024-03-31"]}]})
    march = values.over_time(TIMES, metric, "month", date(2024, 4, 30)).values
    check("a metric with a range counts its last day", [v.value for v in march] == [5.0, 0.0], march)

    print("\n" + (f"FAILED: {len(FAIL)}: {FAIL}" if FAIL else "all checks passed"))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
