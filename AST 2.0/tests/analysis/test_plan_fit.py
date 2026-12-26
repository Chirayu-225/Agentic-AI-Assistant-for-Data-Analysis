"""
test_plan_fit.py - what the double calculation cannot see: that a plan asks for something that is not in the data, leaves out what the
question names, or that only a part of the answer is shown.

Before, all of these answers were shown as cross-checked and nothing was said: 1,000 of 3,000 customers, no revenue for "c00005" (it is
C00005 in the data), the total of everything for "shipped orders", one of two regions with the same total.

Run from the "AST 2.0" folder:   python -m tests.analysis.test_plan_fit
"""
from __future__ import annotations

import json
import os
import sys

os.environ.setdefault("AUDIT_LOG_DISABLED", "1")

import pandas as pd

from analysis import analysis_service as svc, plan_fit, query_engine as qe, query_plan as qp

FAIL: list = []
SUM = {"agg": "sum", "column": "amount", "as": "total_amount"}
COUNT = {"agg": "count", "as": "row_count"}


def check(label, ok, detail=""):
    print(f"[{'OK' if ok else 'FAIL'}] {label}" + (f" - {detail}" if not ok else ""))
    if not ok:
        FAIL.append(label)


N = 3000
ORDERS = pd.DataFrame({"customer": [f"C{i:05d}" for i in range(N)], "region": ["North", "South", "East", None] * (N // 4), "status": (["Paid", "Shipped", "New", "Paid", None] * N)[:N],
                       "country": (["IN", "US", "OR"] * N)[:N], "amount": [10.0, 10.0, 5.0, 1.0] * (N // 4), "paid_amount": 1})


def ask(question: str, plan: dict, table: pd.DataFrame = ORDERS) -> dict:
    real, qe.llm_with_fallback = qe.llm_with_fallback, lambda *a, **k: json.dumps(plan)
    try:
        return svc.run_analysis_from_cleaned_df(table, question, "s")
    finally:
        qe.llm_with_fallback = real


status = lambda out: (out.get("verification") or {}).get("status")
where = lambda column, op, value: {"column": column, "op": op, "value": value}


def main() -> int:
    print("== only the first rows ==")
    each = {"select": [SUM], "group_by": ["customer"]}
    out = ask("What is the summed amount for each customer?", each)
    check("1,000 of 3,000 groups: it is said", out["remarks"] == ["Showing the first 1,000 of 3,000 rows."] and out["totalRowCount"] == N and out["rowCount"] == 1000 and out["truncated"] is True, (out.get("remarks"), out.get("totalRowCount")))
    check("... and it stays cross-checked", status(out) == "verified")
    out = ask("What is the summed amount for each customer?", {**each, "limit": 50})
    check("a limit that the question does not name is said too", out["remarks"] == ["Showing the first 50 of 3,000 rows."], out.get("remarks"))
    for question, limit in (("Show the summed amount of 50 customers", 50), ("Show the summed amount of three customers", 3)):
        out = ask(question, {**each, "limit": limit})
        check(f"{question}: this is all that was asked for", out["remarks"] == [] and out["totalRowCount"] == limit and out["truncated"] is False, out.get("remarks"))
    out = ask("List all customers with their region", {"select": [{"column": "customer"}, {"column": "region"}]})
    check("a list of rows says it as well", out["remarks"] == ["Showing the first 1,000 of 3,000 rows."], out.get("remarks"))
    out = ask("Summed amount for each customer", each, ORDERS.head(1000))
    check("exactly 1,000 groups: nothing is missing", out["remarks"] == [] and out["truncated"] is False, out.get("remarks"))
    big = pd.concat([ORDERS] * 3, ignore_index=True).assign(customer=[f"C{i:05d}" for i in range(3 * N)])
    out = ask("Summed amount for each customer", {**each, "limit": 10000}, big)
    check("more rows than a page shows", out["remarks"] == ["Showing the first 5,000 of 9,000 rows."] and out["totalRowCount"] == 3 * N, out.get("remarks"))
    plan = qp.validate_plan(each, ORDERS)
    real, qp.count_rows = qp.count_rows, lambda p, d: 2999
    try:
        found = plan_fit.cut(plan, ORDERS, qp.execute_plan(plan, ORDERS).frame)
    finally:
        qp.count_rows = real
    check("the number is only given when both computations find it", found[0] is None and "There are more" in plan_fit.first_of(1000, None), found)

    print("\n== others with the same value ==")
    top = {"select": [SUM], "group_by": ["region"], "order_by": [{"by": "total_amount", "dir": "desc"}], "limit": 1}
    out = ask("Which region has the highest summed amount?", top)
    check("two regions with the same total", out["remarks"] == ["1 more row has the same value of total_amount as the last one shown."] and out["totalRowCount"] == 1, out.get("remarks"))
    out = ask("Which region has the highest summed amount?", top, ORDERS[ORDERS.region != "South"])
    check("one region alone: nothing is said", out["remarks"] == [], out.get("remarks"))

    print("\n== a value that is not in the data ==")
    for op, value, words in (("=", "c00005", "but there is “C00005”"), ("=", "C99999", "Check the spelling"), ("in", ["C00001", "c00005"], "“c00005”"), ("!=", "c00005", "“c00005”"), ("not_in", ["nobody"], "“nobody”"), ("contains", "xyz", "no text in customer contains")):
        out = ask(f"What is the summed amount of customer {value}?", {"select": [SUM], "filters": [where("customer", op, value)]})
        check(f"{op} {value}: shown, not as cross-checked", out["success"] and status(out) == "unverified" and words in out["basis"] and "NOT cross-checked" in out["basis"], (status(out), out.get("basis")))
    for op, value in (("=", "C00005"), ("contains", "c0000"), ("in", ["C00001", "C00002"])):
        out = ask(f"What is the summed amount of customer {value}?", {"select": [SUM], "filters": [where("customer", op, value)]})
        check(f"{op} {value}: cross-checked", status(out) == "verified", out.get("basis"))
    out = ask("How many orders have an amount of 7?", {"select": [COUNT], "filters": [where("amount", "=", 7)]})
    check("a number that no row has is an answer: 0", status(out) == "verified" and out["resultData"][0]["row_count"] == 0, out)

    print("\n== a value of the question that the plan does not use ==")
    out = ask("What is the summed amount of shipped orders?", {"select": [SUM]})
    check("shown, not as cross-checked, with the reason", status(out) == "unverified" and "the question names “Shipped”, a value of status" in out["basis"], out.get("basis"))
    for question, plan in (("What is the summed amount of shipped orders?", {"select": [SUM], "filters": [where("status", "=", "Shipped")]}), ("Summed amount of shipped orders", {"select": [SUM], "filters": [where("status", "contains", "ship")]}),
                           ("Compare shipped with new by status: summed amount", {"select": [SUM], "group_by": ["status"]}), ("What is the summed paid_amount?", {"select": [{"agg": "sum", "column": "paid_amount", "as": "s"}]}),
                           ("What is the summed paid amount?", {"select": [{"agg": "sum", "column": "paid_amount", "as": "s"}]}), ("Summed amount in all or some of the new files", {"select": [SUM]}),
                           ("Summed amount of orders that are not shipped", {"select": [SUM], "filters": [where("status", "!=", "Shipped")]})):
        out = ask(question, plan)
        check(f"{question}: cross-checked", status(out) == "verified", out.get("basis"))
    out = ask("Summed amount of the paid ones and the shipped ones", {"select": [SUM], "filters": [where("status", "in", ["Paid"])]})
    check("one of two values is missing in the plan", status(out) == "unverified" and "Shipped" in out["basis"], out.get("basis"))
    check("IN is a country, in is a word", status(ask("Summed amount in IN", {"select": [SUM]})) == "unverified")

    print("\n== blanks ==")
    out = ask("How many orders are not paid?", {"select": [COUNT], "filters": [where("status", "!=", "Paid")]})
    blanks = int(ORDERS.status.isna().sum())
    check("rows without a status are left out, and it is said how many", out["remarks"] == [f"{blanks} rows with nothing in status are not counted: a condition with “not” leaves out blanks."] and status(out) == "verified", out.get("remarks"))
    out = ask("How many orders of the north are not paid?", {"select": [COUNT], "filters": [where("status", "!=", "Paid"), where("region", "=", "North")]})
    n = int((ORDERS.status.isna() & (ORDERS.region == "North")).sum())
    check("... counted with the other conditions", out["remarks"][0].startswith(f"{n} rows with nothing"), (n, out.get("remarks")))
    out = ask("Summed amount by region", {"select": [SUM], "group_by": ["region"]})
    check("a group without a name is explained", out["remarks"] == ["The group without a name holds the rows with nothing in region."], out.get("remarks"))

    print("\n== a shortcut that shows a part ==")
    out = svc.run_analysis_from_cleaned_df(ORDERS, "sort by amount", "s")
    check("a sorted table says that only 20 of its rows are shown", out.get("remarks") == ["Showing the first 20 of 3,000 rows."] and out.get("totalRowCount") == N, out.get("remarks"))
    from api import _ANSWER_FIELDS
    check("what is said is saved with the answer", "remarks" in _ANSWER_FIELDS)

    print("\n" + (f"FAILED: {len(FAIL)}: {FAIL}" if FAIL else "all checks passed"))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
