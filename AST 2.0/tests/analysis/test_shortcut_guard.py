"""
test_shortcut_guard.py — the no-LLM shortcut layer must answer only plain
whole-column questions. Before this fix, "list the regions ranked by total
revenue" silently returned the grand total (one number) with HIGH confidence.

Run: python -m tests.analysis.test_shortcut_guard
"""
import os, sys
import pandas as pd
os.environ.setdefault("AUDIT_LOG_DISABLED", "1")
from analysis.query_engine import detect_shortcut

df = pd.DataFrame({"region": ["N", "S"], "revenue": [1, 2], "units": [3, 4], "order_date": ["a", "b"]})
FAIL = []
cases = [  # (question, should a shortcut fire?)
    ("What is the total revenue?", True), ("sum of revenue", True), ("average of units", True),
    ("highest revenue", True), ("what is the lowest units", True), ("How many rows are in the dataset?", True),
    ("list the regions ranked by total revenue", False), ("which region has the highest total revenue", False),
    ("total revenue by region", False), ("sum of revenue per region", False), ("average units for each region", False),
    ("total revenue and units", False), ("top 3 regions by revenue", False), ("compare revenue across regions", False),
    ("Plot total revenue by region as a bar chart", False),
]
for q, want in cases:
    got = detect_shortcut(q, df) is not None
    ok = got == want
    print(f"[{'OK' if ok else 'FAIL'}] {q!r} -> shortcut={'yes' if got else 'no'} (want {'yes' if want else 'no'})")
    if not ok:
        FAIL.append(q)
check = detect_shortcut("What is the total revenue?", df)
if check != "result = df['revenue'].sum()":
    FAIL.append("wrong code"); print("[FAIL] wrong generated code:", check)
# The words of the question are compared as whole words. "the" is in other_costs, "head" in headcount and "tail" in retail.
near = pd.DataFrame({"other_costs": [1.0, 2.0], "revenue": [10.0, 20.0], "unit_cost": [3, 4], "unit_price": [5, 6], "price": [7, 8], "headcount": [1, 2],
                     "missing_parts": [0, 1], "department": ["Retail", "Finance"], "customer": ["C00005", "C00006"]})
near = pd.concat([near, pd.DataFrame({"customer": [f"X{i}" for i in range(60)]})], ignore_index=True)
for q, want in [("What is the total revenue?", "result = df['revenue'].sum()"), ("What is the average of unit price?", "result = df['unit_price'].mean()"),
                ("what is the highest price", "result = df['price'].max()"), ("total missing parts", "result = df['missing_parts'].sum()"), ("What is the total headcount?", "result = df['headcount'].sum()"),
                ("What is the average headcount by department?", None), ("How many lines are there for retail?", None), ("How many detailed remarks are there?", None),
                ("What is the total profit?", None), ("total cost", None), ("total revenue for C00005", None), ("average of unit cost and unit price", None),
                ("What is the average size of an order?", None), ("How many missing values for retail?", None), ("What are the financial results?", None),
                ("How many missing values are there?", "result = df.isnull().sum().rename('null_count').to_frame()"), ("missing values in each column", "result = df.isnull().sum().rename('null_count').to_frame()"),
                ("show the head", "result = df.head(5)"), ("show first 10 rows", "result = df.head(10)"), ("show the tail", "result = df.tail(5)"), ("are there duplicate rows?", "result = df.duplicated().sum()"),
                ("describe the data", "result = df.describe(include='all')"), ("sort by unit price", "result = df.sort_values('unit_price', ascending=False).head(20)"),
                ("unique values of department", "result = df['department'].value_counts().to_frame('count')")]:
    got = detect_shortcut(q, near)
    print(f"[{'OK' if got == want else 'FAIL'}] {q!r} -> {got}")
    if got != want:
        FAIL.append(q)
print("=" * 70)
if FAIL:
    print(f"DONE — {len(FAIL)} FAILURE(S): {FAIL}"); sys.exit(1)
print("DONE — all checks passed.")
