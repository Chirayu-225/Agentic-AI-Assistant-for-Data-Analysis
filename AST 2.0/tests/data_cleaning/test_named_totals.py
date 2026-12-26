"""
test_named_totals.py - a total that says what it sums, such as "East Total" from Excel's command Subtotal, is not counted as data.

Before, only "Total", "Grand Total", "Subtotal" and "Sum" were known. "East Total" stayed as a record, so every sum was twice as high and
every average by group had groups that do not exist, and the answers were called cross-checked.

Run from the "AST 2.0" folder:   python -m tests.data_cleaning.test_named_totals
"""
from __future__ import annotations

import io
import os
import sys
import time

os.environ.setdefault("AUDIT_LOG_DISABLED", "1")

import pandas as pd

from data_cleaning import clean_check, clean_engine, clean_read, total_rows
from data_cleaning.cleaning import rule_based_clean
from data_cleaning.stage0_bridge import repair

FAIL: list = []


def check(label, ok, detail=""):
    print(f"[{'OK' if ok else 'FAIL'}] {label}" + (f" - {detail}" if not ok else ""))
    if not ok:
        FAIL.append(label)


def cleaned(rows: list) -> tuple:
    table, log = rule_based_clean(pd.DataFrame(rows[1:], columns=rows[0]))
    return table, " ".join(log)


def csv(rows: list) -> bytes:
    return "\n".join(",".join("" if c is None else str(c) for c in r) for r in rows).encode()


def aside(rows: list) -> int:
    return sum(1 for x in clean_read.read(csv(rows))["excluded"] if x["reason"] == "total_row")


def both(rows: list) -> tuple:
    """How many rows stay: in the cleaning of a table (an Excel file), and in the reader of a CSV file."""
    return len(cleaned(rows)[0]), len(clean_read.read(csv(rows))["rows"])


NAMES = ["region", "product", "sales", "units"]
EXCEL = [NAMES, ["East", "Pen", 100, 1], ["East", "Ink", 200, 2], ["East Total", None, 300, 3], ["North", "Pen", 50, 4], ["North Total", None, 50, 4],
         ["West", "Pen", 70, 1], ["West", "Ink", 30, 9], ["West Total", None, 100, 10], ["Grand Total", None, 450, 17]]


def main() -> int:
    print("== what is a label ==")
    for text, name in (("Total", ""), ("Grand Total:", ""), ("Sum", ""), ("East Total", "east"), ("EAST  subtotal", "east"), ("Total for East", "east"), ("Total: East", "east"), ("Net Total", "net"), ("Overall", "overall"),
                       ("Dim Sum", None), ("Totally", None), ("Teetotal", None), ("Sum of us", None), ("East", None), ("", None), (None, None)):
        check(f"{text!r} names {name!r}", total_rows.name_in(text) == name, total_rows.name_in(text))

    print("\n== subtotals as Excel writes them ==")
    table, log = cleaned(EXCEL)
    check("the table keeps its 5 records, and a group of one record too", len(table) == 5 and table["sales"].sum() == 450 and set(table["region"]) == {"East", "North", "West"}, table)
    check("... and it is said how many rows were set aside", "Excluded 4 total/summary row(s)" in log, log)
    check("a CSV file is read the same way", both(EXCEL) == (5, 5) and aside(EXCEL) == 4, both(EXCEL))
    repaired, notes, _ = repair(csv(EXCEL))
    check("... also by the reader that the app uses first, with a note", repaired is not None and len(pd.read_csv(io.BytesIO(repaired))) == 5 and "4 total rows" in " ".join(notes), notes)
    done = clean_engine.clean(csv(EXCEL), "sales.csv")
    check("the cleaning in the app does so too, and its own check agrees", len(done.result.frame()) == 5 and done.verdict.ok, done.verdict.problems)
    check("the check knows the label of its own: a record under that reason is lost data", clean_check._explained("total_row", ["East Total", "", "300"], 3, 1, NAMES) and not clean_check._explained("total_row", ["East", "Pen", "100"], 3, 1, NAMES))

    print("\n== groups in groups ==")
    outer = [["year", "region", "sales"], ["Y1", "North", 10], ["Y1", "North", 20], [None, "North Total", 30], ["Y1", "South", 5], [None, "South Total", 5], ["Y1 Total", None, 35],
             ["Y2", "South", 7], ["Y2", "South", 8], [None, "South Total", 15], ["Y2 Total", None, 15], ["Grand Total", None, 50]]
    check("two levels, and South at the end of one year and the start of the next", both(outer) == (5, 5), both(outer))
    pivot = [["region", "city", "sales"], ["East", "Pune", 10], [None, "Goa", 21], ["East Total", None, 31], ["West", "Agra", 4], [None, "Leh", 9], ["West Total", None, 13], ["Grand Total", None, 44]]
    check("a pivot table that writes the name of a group once", both(pivot) == (4, 4), both(pivot))
    repeated = [["year", "region", "sales"], ["Y1", "North", 10], ["Y1", "North", 20], ["Y1", "North Total", 30], ["Y1", "South", 5], ["Y1", "South Total", 5], ["Y1 Total", None, 35]]
    check("... and one that repeats the outer names", both(repeated) == (3, 3), both(repeated))
    years = [["year", "city", "sales"], *([y, c, x] for y, c, x in ((2023, "Pune", 10), (2023, "Goa", 25))), ["2023 Total", None, 35], [2024, "Pune", 7], [2024, "Goa", 4], ["2024 Total", None, 11], ["Grand Total", None, 46]]
    check("a year as the name of the group", both(years) == (4, 4), both(years))
    third = [["day", "shop", "team", "sales"], ["d1", "s1", "Red", 10], ["d2", "s2", "Red", 15], [None, None, "Red Total", 25], ["d3", "s3", "Blue", 40], [None, None, "Blue Total", 40], [None, None, "Grand Total", 65]]
    check("the label in the third column", both(third) == (3, 3), both(third))

    print("\n== another name ==")
    sales = lambda *last: [["item", "sales", "units"], ["Pen", 120, 3], ["Ink", 230, 5], ["Cap", 310, 7], *last]
    check("“Net Total” of all rows", both(sales(["Net Total", 660, 15])) == (3, 3))
    check("“Total sales”: no group has that name, two sums agree", both(sales(["Total sales", 660, 15])) == (3, 3))
    for name, rows in (("Total Care Plan", [["name", "price"], ["Total Care Plan", 10], ["Basic", 5]]), ("Vitamin Total beside two that make 10", [["name", "price"], ["Zinc", 5], ["Iron", 5], ["Vitamin Total", 10]]),
                       ("a product with its other cells filled", [["name", "maker", "price"], ["Zinc", "A", 120], ["Iron", "B", 230], ["Salt", "C", 310], ["Vitamin Total", "D", 660]]),
                       ("Dim Sum", [["dish", "price"], ["Soup", 120], ["Rice", 230], ["Tea", 310], ["Dim Sum", 660]])):
        check(f"{name} stays", both(rows) == (len(rows) - 1,) * 2, both(rows))
    wrong = [r if r[0] != "East Total" else ["East Total", None, 999, 77] for r in EXCEL[:-1]]
    table, log = cleaned(wrong)
    check("“East Total” that is not the sum stays, and a person is asked", len(table) == 6 and "KEPT" in log, log)
    check("... in a CSV file too", [f["reason"] for f in clean_read.read(csv(wrong))["flags"]] == ["total_label_only"])
    _, log = cleaned([["name", "maker", "price"], ["Total Care", "A", 12], ["Zinc", "B", 5]])
    check("nothing is said about a product called Total Care", "KEPT" not in log, log)

    print("\n== a file made to be slow ==")
    many = [["k", "g", "v"]]
    for i in range(15000):
        many += [["x", "x", 1], ["x Total" if i % 2 else None, None if i % 2 else "x Total", 1]]
    start = time.perf_counter()
    cleaned(many)
    clean_read.read(csv(many))
    took = time.perf_counter() - start
    check("30,000 rows, half of them totals, take a few seconds", took < 20, took)
    print(f"({took:.1f} s)")

    print("\n" + (f"FAILED: {len(FAIL)}: {FAIL}" if FAIL else "all checks passed"))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
