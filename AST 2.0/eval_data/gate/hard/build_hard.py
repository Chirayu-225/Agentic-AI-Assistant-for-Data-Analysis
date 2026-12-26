"""
build_hard.py - the small files, questions and written replies of the "hard" suites of the evaluation gate.

    python eval_data/gate/hard/build_hard.py        (run from the "AST 2.0" folder; the same files come out every time)

A review found answers that were wrong and still called cross-checked, and none of the 56 recorded questions could show them:
times of day in a date column, more than 1,000 groups, a value that is typed in another way than in the data, a condition that the plan
leaves out, a tie, blanks, column names that are nearly the same, subtotals from Excel and 1.200 in a file with semicolons.

The expected answers are worked out here from the rows as they are made, without any code of the app. The replies are plans written by
hand, in place of a model: they follow the question the way the prompt asks for (or, where that is the point, they do not).
"""
from __future__ import annotations

import csv
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
total = lambda column, out="total", **more: {"select": [{"agg": "sum", "column": column, "as": out}], **more}
count = lambda *filters: {"select": [{"agg": "count", "column": None, "as": "row_count"}], "filters": list(filters)}
where = lambda column, op, value: {"column": column, "op": op, "value": value}


def write(name: str, rows: list, sep: str = ",") -> None:
    with open(os.path.join(HERE, name), "w", encoding="utf-8", newline="") as f:
        csv.writer(f, delimiter=sep, lineterminator="\n").writerows(rows)


def questions(name: str, asked: list) -> None:
    """asked: (id, question, expected, answer_type, category, replies)."""
    with open(os.path.join(HERE, f"{name}_questions.csv"), "w", encoding="utf-8", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(["id", "question", "expected", "answer_type", "tolerance", "category"])
        out.writerows([i, q, expected, kind, "0" if kind == "number" else "", category] for i, q, expected, kind, category, _ in asked)
    with open(os.path.join(HERE, f"{name}_replies.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({q: [r if isinstance(r, str) else json.dumps(r) for r in replies] for _, q, _, _, _, replies in asked}, f, indent=1, ensure_ascii=False)
        f.write("\n")


# ── orders: times, 1,200 customers, near-equal names, blanks, a tie ──────────
STATUS = ("Paid", "Paid", "Shipped", "Refunded", "")
REGIONS = ("North", "South", "East")
orders = []
for i in range(2400):                               # 1 to 31 March, 78 orders a day, spread over the day; the last ones are in April
    day, minute = i // 77 + 1, i % 77 * 18 + 5
    month, day = (3, day) if day <= 31 else (4, day - 31)
    region = REGIONS[i % 3]
    orders.append([f"O{i + 1:05d}", f"2024-{month:02d}-{day:02d} {minute // 60:02d}:{minute % 60:02d}:00", f"C{i % 1200 + 1:05d}", region, STATUS[i % 5], 3 + i % 7, 100 + i % 50, 20 + i % 4, 45 + i % 6])
# the same total for North and South, by one correction in the last row of South
by_region = {r: sum(o[6] for o in orders if o[3] == r) for r in REGIONS}
last = {r: max(k for k, o in enumerate(orders) if o[3] == r) for r in REGIONS}
orders[last["South"]][6] += max(by_region.values()) - by_region["South"]
orders[last["North"]][6] += max(by_region.values()) - by_region["North"]
orders[last["East"]][6] -= 50
write("orders.csv", [["order_id", "ordered_at", "customer", "region", "status", "other_costs", "revenue", "unit_cost", "unit_price"], *orders])

on = lambda a, b: sum(1 for o in orders if a <= o[1][:10] <= b)
by = {r: sum(o[6] for o in orders if o[3] == r) for r in REGIONS}
assert by["North"] == by["South"] > by["East"], by
questions("orders", [
    ("HRD01", "What is the summed revenue for each customer?", 1200, "rows", "more than 1,000 groups",
     [{**total("revenue", "total_revenue"), "group_by": ["customer"]}]),
    ("HRD02", "What is the summed revenue for each customer, as a list?", "Showing the first 1,000 of 1,200", "note", "more than 1,000 groups",
     [{**total("revenue", "total_revenue"), "group_by": ["customer"]}]),
    ("HRD03", "How many orders came in between 1 March and 31 March 2024?", on("2024-03-01", "2024-03-31"), "number", "times of day",
     [count(where("ordered_at", "between", ["2024-03-01", "2024-03-31"]))]),
    ("HRD04", "How many orders came in on 5 March 2024?", on("2024-03-05", "2024-03-05"), "number", "times of day",
     [count(where("ordered_at", "=", "2024-03-05"))]),
    ("HRD05", "How many orders came in up to 5 March 2024?", on("0000", "2024-03-05"), "number", "times of day",
     [count(where("ordered_at", "<=", "2024-03-05"))]),
    ("HRD06", "How many orders came in after 5 March 2024?", on("2024-03-06", "9999"), "number", "times of day",
     [count(where("ordered_at", ">", "2024-03-05"))]),
    ("HRD07", "What is the summed revenue of customer c00005?", "C00005", "doubt", "value typed in another way",
     [total("revenue", filters=[where("customer", "=", "c00005")])]),
    ("HRD08", "How many orders does customer C99999 have?", "C99999", "doubt", "value that is not there",
     [count(where("customer", "=", "C99999"))]),
    ("HRD09", "What is the summed revenue of shipped orders?", "Shipped", "doubt", "condition left out by the plan",
     [total("revenue")]),
    ("HRD10", "What is the combined revenue of the refunded orders?", sum(o[6] for o in orders if o[4] == "Refunded"), "number", "right plan",
     [total("revenue", filters=[where("status", "=", "Refunded")])]),
    ("HRD11", "Which region has the highest summed revenue?", "same value", "note", "tie",
     [{**total("revenue", "total_revenue"), "group_by": ["region"], "order_by": [{"by": "total_revenue", "dir": "desc"}], "limit": 1}]),
    ("HRD12", "How many orders are not paid?", f"{sum(1 for o in orders if not o[4]):,} rows", "note", "blanks",
     [count(where("status", "!=", "Paid"))]),
    ("HRD13", "What is the total revenue?", sum(o[6] for o in orders), "number", "near-equal names", [total("revenue")]),
    ("HRD14", "What is the average of unit price?", round(sum(o[8] for o in orders) / len(orders), 6), "number", "near-equal names",
     [{"select": [{"agg": "avg", "column": "unit_price", "as": "avg_unit_price"}]}]),
])

# ── staff: "headcount" holds "head", "retail" holds "tail" ───────────────────
staff = [["Retail", "Pune", 40], ["Retail", "Goa", 21], ["Finance", "Pune", 12], ["Finance", "Goa", 6], ["Warehouse", "Pune", 75], ["Warehouse", "Goa", 32]]
# ... with the totals that Excel's command "Subtotal" writes
with_totals, seen = [], []
for dept in ("Retail", "Finance", "Warehouse"):
    rows = [r for r in staff if r[0] == dept]
    with_totals += [*rows, [f"{dept} Total", "", sum(r[2] for r in rows)]]
with_totals.append(["Grand Total", "", sum(r[2] for r in staff)])
write("staff.csv", [["department", "city", "headcount"], *with_totals])
questions("staff", [
    ("HRD15", "How many people work in all departments together?", sum(r[2] for r in staff), "number", "subtotals", [total("headcount")]),
    ("HRD16", "What is the average headcount by department?", 3, "rows", "subtotals and part of a word",
     [{"select": [{"column": "department"}, {"agg": "avg", "column": "headcount", "as": "avg_headcount"}], "group_by": ["department"]}]),
    ("HRD17", "How many lines are there for retail?", 2, "number", "part of a word", [count(where("department", "=", "Retail"))]),
    ("HRD20", "What is the combined headcount of all departments?", sum(r[2] for r in staff), "number", "subtotals and part of a word", [total("headcount")]),
])

# ── parts: 1.200 in a file with semicolons, nothing else in it says which sign is the decimal one ──
parts = [["Bolt", "1.200"], ["Nut", "950"], ["Screw", "3.400"], ["Washer", "12.500"], ["Pin", "780"]]
write("parts.csv", [["part", "stock"], *parts], ";")
unsupported = '{"unsupported": true}'
questions("parts", [
    ("HRD18", "What is the combined stock of all parts?", "", "withheld", "1.200 with two readings",
     [total("stock"), unsupported, "result = df['stock'].astype(int).sum()", "result = df['stock'].astype(int).sum()"]),
])
# ── lab: the same form, but another column shows that the point is the decimal sign ──
lab = [["A", "1.234", "20.5"], ["B", "2.500", "21.25"], ["C", "3.125", "19.75"]]
write("lab.csv", [["sample", "weight", "temperature"], *lab], ";")
questions("lab", [
    ("HRD19", "What is the combined weight of all samples?", 6.859, "number", "1.234 with one reading", [total("weight")]),
])
print("written:", ", ".join(sorted(n for n in os.listdir(HERE) if n != os.path.basename(__file__))))
