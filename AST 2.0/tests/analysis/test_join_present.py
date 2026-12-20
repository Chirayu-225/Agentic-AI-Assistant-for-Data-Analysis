"""
test_join_present.py - the chart, the one-line takeaway and the plain-English summary of a join result.

  * the chart comes from a fixed rule, or not at all
  * every figure in the takeaway is right, and a share of the total is claimed only when the number really adds up
  * the summary says what the SQL does, word for word; anything unfamiliar gives no summary, never a guess

Run from the "AST 2.0" folder:   python -m tests.analysis.test_join_present     (no model, no network)
"""
import duckdb
import pandas as pd

from analysis import join_present as jp
from analysis import sql_reader as sr

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


CUSTOMERS = pd.DataFrame({"customer_id": [1, 2, 3, 4, 5, 6], "country": ["India", "Japan", "Brazil", "Kenya", "Peru", "Chile"],
                          "joined": pd.to_datetime(["2024-01-01"] * 6)})
ORDERS = pd.DataFrame({"order_id": range(12), "customer_id": [1, 1, 1, 1, 2, 2, 2, 3, 3, 4, 5, 6],
                       "amount": [100, 100, 100, 100, 60, 60, 60, 50, 50, 10, 5, 5], "quantity": [1] * 12,
                       "day": pd.to_datetime(["2024-01-05", "2024-02-05", "2024-03-05"] * 4)})
FRAMES = {"orders": ORDERS, "customers": CUSTOMERS}
JOIN = "FROM orders o JOIN customers c ON o.customer_id = c.customer_id"


def present(sql, frames=None):
    frames = frames or FRAMES
    q = sr.read_query(f'result = con.sql("""{sql}""").df()')
    con = duckdb.connect(":memory:")
    for n, f in frames.items():
        con.register(n, f)
    df = con.sql(sql).df()
    con.close()
    sel = sr.selects(q, {t: list(f.columns) for t, f in frames.items()})[0] if q else None
    chart = jp.pick_chart(df)
    line = jp.takeaway(df, chart, bool(chart) and jp.adds_up(sel, df, chart["yName"]), "LIMIT_MODIFIER" not in (q.modifiers if q else {}))
    return chart, line, jp.summarise(q, sel)


def main():
    print("== the chart rule ==")
    chart, line, _ = present(f"SELECT c.country, SUM(o.amount) AS revenue {JOIN} GROUP BY 1 ORDER BY 2 DESC")
    check("one category and one number: a bar chart", chart["type"] == "bar" and chart["x"][0] == "India" and chart["y"][0] == 400
          and chart["title"] == "revenue by country", chart)
    check("takeaway: the share of the top 3, computed (680 of 700)", line == "Top 3 countries make up 97% of the total revenue.", line)
    chart, line, _ = present("SELECT date_trunc('month', day) AS month, SUM(amount) AS revenue FROM orders GROUP BY 1 ORDER BY 1 DESC")
    check("one date and one number: a line chart, in date order", chart["type"] == "line" and chart["x"] == ["2024-01-01", "2024-02-01", "2024-03-01"], chart)
    first, last = chart["y"][0], chart["y"][-1]
    check("takeaway: from, to and the change", line == f"Revenue went from {first:,.0f} (2024-01-01) to {last:,.0f} (2024-03-01), "
          f"{'up' if last > first else 'down'} {abs(last - first) / first * 100:.0f}%.", line)
    for name, df in {
        "two numbers": pd.DataFrame({"c": ["a", "b"], "x": [1, 2], "y": [1, 2]}),
        "two categories": pd.DataFrame({"c": ["a", "b"], "d": ["a", "b"], "y": [1, 2]}),
        "a category that repeats": pd.DataFrame({"c": ["a", "a"], "y": [1, 2]}),
        "one row": pd.DataFrame({"c": ["a"], "y": [1]}),
        "too many bars": pd.DataFrame({"c": [str(i) + "x" for i in range(31)], "y": range(31)}),
        "only text": pd.DataFrame({"c": ["a", "b"]}),
        "an empty result": pd.DataFrame({"c": [], "y": []}),
    }.items():
        check(f"no chart for {name}", jp.pick_chart(df) is None and jp.takeaway(df, None, True, True) is None, jp.pick_chart(df))
    chart = jp.pick_chart(pd.DataFrame({"customer_id": [7, 8], "name": ["a", "b"], "total": [1, 2]}))
    check("an id is neither the number nor the label when there is a name", chart["xName"] == "name" and chart["yName"] == "total", chart)
    chart = jp.pick_chart(pd.DataFrame({"customer_id": [7.0, 8.0], "total": [1, 2]}))
    check("an id is the label when there is nothing else", chart["type"] == "bar" and chart["x"] == ["7", "8"], chart)
    chart = jp.pick_chart(pd.DataFrame({"year": [2024, 2023], "total": [1, 2]}))
    check("years are dates", chart["type"] == "line" and chart["x"] == ["2023", "2024"], chart)
    chart = jp.pick_chart(pd.DataFrame({"c": ["a", None, "b"], "total": [1, 2, None]}))
    check("a blank label is named and a blank number is left out", chart["x"] == ["a", "(empty)"] and chart["y"] == [1, 2], chart)

    print("\n== the takeaway ==")
    _, line, _ = present(f"SELECT c.country, AVG(o.amount) AS avg_order {JOIN} GROUP BY 1")
    check("an average has no share of a total", "%" not in line and "highest avg order" in line, line)
    _, line, _ = present(f"SELECT c.country, COUNT(DISTINCT o.order_id) AS n {JOIN} GROUP BY 1")
    check("nor has a count of different values", "%" not in line, line)
    _, line, _ = present(f"SELECT c.country, SUM(o.amount) AS revenue {JOIN} GROUP BY 1 HAVING SUM(o.amount) > 20")
    check("nor a result with groups filtered out", "%" not in line, line)
    _, line, _ = present(f"SELECT c.country, SUM(o.amount) AS revenue {JOIN} GROUP BY 1 ORDER BY 2 DESC LIMIT 2")
    check("a cut result speaks only of the rows shown", line == "Among the rows shown, India has the highest revenue (400) and Japan the lowest (180).", line)
    few = pd.DataFrame({"region": ["N", "S"], "units": [30, 10]})
    check("few groups: the largest one's share", jp.takeaway(few, jp.pick_chart(few), True, True) == "N makes up 75% of the total units.")
    tie = pd.DataFrame({"region": ["N", "S", "E"], "units": [30, 30, 10]})
    check("a tie is called a tie", jp.takeaway(tie, jp.pick_chart(tie), True, True) == "The highest units is 30, shared by 2 regions.",
          jp.takeaway(tie, jp.pick_chart(tie), True, True))
    same = pd.DataFrame({"region": ["N", "S"], "units": [5, 5]})
    check("all the same", jp.takeaway(same, jp.pick_chart(same), False, True) == "Every region has the same units: 5.")
    neg = pd.DataFrame({"region": ["N", "S", "E"], "net": [30, -20, 10]})
    check("negative values have no shares", "%" not in jp.takeaway(neg, jp.pick_chart(neg), True, True))
    zero = pd.DataFrame({"year": [2023, 2024], "n": [0, 5]})
    check("no percentage from zero", jp.takeaway(zero, jp.pick_chart(zero), True, True) == "N went from 0 (2023) to 5 (2024).")
    check("rounding never says 100% or 0% when it is not", (jp._percent(0.999), jp._percent(0.001), jp._percent(1.0)) == ("more than 99%", "less than 1%", "100%"))

    print("\n== the summary ==")
    _, _, text = present(f"SELECT c.country, SUM(o.amount) AS revenue, COUNT(*) AS n {JOIN} WHERE o.amount > 5.5 AND c.country IN ('India', 'Peru') "
                         "GROUP BY c.country HAVING SUM(o.amount) >= 10 ORDER BY revenue DESC LIMIT 5")
    check("tables, join, filters, groups, columns, order and limit", text ==
          "Uses orders and customers. Joins customers where orders.customer_id equals customers.customer_id, keeping only rows that match on "
          "both sides. Keeps only rows where amount is more than 5.5 and country is one of \"India\", \"Peru\". Groups the rows by country and "
          "shows country, the total of amount (shown as revenue) and the number of rows (shown as n). Keeps only groups where the total of amount "
          "is at least 10. Sorts by revenue (highest first). Stops after 5 rows.", text)
    _, _, text = present("SELECT * FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id WHERE o.day >= DATE '2024-02-01' OR o.order_id IS NULL")
    check("LEFT JOIN, dates, OR and empty", text == "Uses customers and orders. Joins orders where customers.customer_id equals orders.customer_id, "
          "keeping every row of customers. Keeps only rows where day is on or after 2024-02-01 or order_id is empty. Shows all columns.", text)
    _, _, text = present(f"SELECT c.country, ROUND(SUM(o.amount * o.quantity), 2) AS v {JOIN} GROUP BY 1 ORDER BY 1")
    check("arithmetic, rounding and positions", "the total of amount times quantity (rounded to 2 decimals) (shown as v)" in text and
          "Groups the rows by country" in text and "Sorts by country (lowest first)" in text, text)
    _, _, text = present(f"SELECT DISTINCT c.country {JOIN} WHERE c.country LIKE 'I%' AND c.country NOT LIKE '%x%'")
    check("text patterns and repeated rows", 'country starts with "I" and country does not contain "x"' in text and "Shows repeated rows once." in text, text)
    for why, sql in {
        "a nested query": "SELECT * FROM orders WHERE customer_id IN (SELECT customer_id FROM customers)",
        "WITH": "WITH t AS (SELECT * FROM orders) SELECT * FROM t",
        "CASE": "SELECT CASE WHEN amount > 50 THEN 'big' ELSE 'small' END AS size FROM orders",
        "an unfamiliar function": "SELECT upper(country) AS u FROM customers",
        "a window": "SELECT order_id, ROW_NUMBER() OVER (ORDER BY amount) AS r FROM orders",
        "a pattern in the middle": "SELECT country FROM customers WHERE country LIKE 'I%a'",
        "a join on more than equal columns": "SELECT o.order_id FROM orders o JOIN customers c ON o.customer_id > c.customer_id",
        "a condition on part of a total": "SELECT SUM(amount) FILTER (WHERE amount > 5) AS s FROM orders",
        "NOT": "SELECT order_id FROM orders WHERE NOT (amount > 5 AND quantity = 1)",
        "an offset": "SELECT order_id FROM orders ORDER BY 1 LIMIT 3 OFFSET 2",
        "two queries combined": "SELECT country FROM customers UNION SELECT country FROM customers",
    }.items():
        check(f"nothing is shown for {why}", present(sql)[2] is None, present(sql)[2])
    check("nothing is shown when the SQL cannot be read", jp.summarise(None, None) is None)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
