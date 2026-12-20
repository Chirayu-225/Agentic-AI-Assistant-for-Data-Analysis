"""
test_join_check.py - the "Join check" under a join result, and the one case where it may say a recount matched.

Checked against real DuckDB results:
  * repeated keys, rows with no match, empty keys and doubled totals are reported in plain words, with the right numbers
  * rows shown, the LIMIT wording and the real total, and the profile of each column
  * "matched" appears only for a pure join that pandas really recounted; every other kind of query says why not
  * a wrong result is caught: rows dropped, rows added, and the right number of rows joined to the wrong keys
  * 300 random joins: the recount always agrees with DuckDB, so there are no false alarms
  * a query that cannot be read changes nothing but the wording, and never the answer

Run from the "AST 2.0" folder:   python -m tests.analysis.test_join_check     (no model, no network)
"""
import random

import duckdb
import numpy as np
import pandas as pd

from analysis import join_check as jc
from analysis import sql_reader as sr

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def code_for(sql):
    return f'result = con.sql("""\n{sql}\n""").df()'


def run(sql, frames):
    con = duckdb.connect(":memory:", config={"enable_external_access": False, "threads": 1})
    try:
        for name, f in frames.items():
            con.register(name, f)
        return con.sql(sql).df()
    finally:
        con.close()


def examine(sql, frames, result=None, large=frozenset(), shown=None, total=None):
    result = run(sql, frames) if result is None else result
    return jc.build_check(sr.read_query(code_for(sql)), frames, set(large), result, len(result) if shown is None else shown, total)


CUSTOMERS = pd.DataFrame({"customer_id": [1, 2, 3, 4], "name": ["Asha", "Ben", "Chen", "Dev"], "credit": [100, 200, 300, 400]})
ORDERS = pd.DataFrame({"order_id": range(1, 9), "customer_id": [1, 1, 1, 2, 2, 9, np.nan, np.nan],
                       "amount": [10.5, 20, 30, 40, 50, 60, 70, 80]})
FRAMES = {"orders": ORDERS, "customers": CUSTOMERS}


def main():
    print("== reading the query ==")
    check("the query is found in the generated snippet", sr.sql_of(code_for("SELECT 1;")) == "SELECT 1")
    for bad in ["result = 1", "result = con.sql(x).df()", "result = (con.sql('select 1').df(), con.sql('select 2').df())",
                "result = con.sql('select 1').df().head(2)", "d = con.sql('select 1').df()\nresult = d.head(1)", "not python ("]:
        check(f"anything else is not read: {bad[:45]!r}", sr.sql_of(bad) is None)
    check("a query with a mistake is not read", sr.read_query(code_for("selec 1")) is None)
    where = sr.read_query(code_for("select a from t where x < 1.5")).node["where_clause"]
    check("a decimal is read with its decimal point", str(sr.constant(where["right"])) == "1.5", str(sr.constant(where["right"])))

    print("\n== warnings ==")
    r = examine("SELECT * FROM customers c JOIN orders o ON c.customer_id = o.customer_id", FRAMES)
    text = " | ".join(r["warnings"])
    check("rows in each table and in the result", r["tables"] == [{"table": "orders", "rows": 8}, {"table": "customers", "rows": 4}]
          and r["resultRows"] == 5, r)
    check("repeated keys: the growth is named", "Rows grew from 4 to 5: orders.customer_id has repeated values, so each row of customers repeats." in text, text)
    check("rows with no match, on both sides", "1 row in orders has no match in customers, so they are left out" in text
          and "2 rows in customers have no match in orders, so they are left out" in text, text)
    check("empty keys", "2 rows in orders have an empty customer_id, so they match nothing." in text, text)
    r = examine("SELECT * FROM orders o LEFT JOIN customers c ON o.customer_id = c.customer_id", FRAMES)
    text = " | ".join(r["warnings"])
    check("LEFT JOIN: unmatched rows are kept with blanks", "no match in customers, so they are kept, with the customers columns blank" in text, text)
    check("no growth is claimed when there is none", "grew" not in text, text)

    sql = "SELECT SUM(c.credit) AS total_credit FROM orders o JOIN customers c ON o.customer_id = c.customer_id"
    r = examine(sql, FRAMES)
    text = " | ".join(r["warnings"])
    check("a total of a repeated table's column is called out (700 instead of 300)", int(run(sql, FRAMES).iloc[0, 0]) == 700
          and "customers.credit is added up after the join" in text and "counted more than once" in text, text)
    r = examine("SELECT SUM(o.amount) AS t FROM orders o JOIN customers c ON o.customer_id = c.customer_id", FRAMES)
    check("a correct total is not", "more than once" not in " ".join(r["warnings"]), r["warnings"])
    r = examine("SELECT SUM(o.amount * c.credit) AS t FROM orders o JOIN customers c ON o.customer_id = c.customer_id", FRAMES)
    check("nor is arithmetic per line", "more than once" not in " ".join(r["warnings"]), r["warnings"])
    both = {"a": pd.DataFrame({"k": [1, 1, 2]}), "b": pd.DataFrame({"k": [1, 1, 3]})}
    r = examine("SELECT * FROM a JOIN b ON a.k = b.k", both)
    check("repeats on both sides", "a.k and b.k both have repeated values, so this join multiplies rows" in " ".join(r["warnings"]), r["warnings"])
    r = examine("SELECT * FROM a JOIN b ON a.k = b.k", {"a": pd.DataFrame({"k": [1, 2]}), "b": pd.DataFrame({"k": [8, 9]})})
    check("nothing matches", r["warnings"][0] == "No value of a.k matches any value of b.k." and r["resultRows"] == 0, r["warnings"])
    clean = {"a": pd.DataFrame({"k": [1, 2]}), "b": pd.DataFrame({"k": [1, 2]})}
    check("a clean join has no warnings", examine("SELECT * FROM a JOIN b ON a.k = b.k", clean)["warnings"] == [])
    r = examine("WITH t AS (SELECT customer_id, SUM(amount) s FROM orders GROUP BY 1) SELECT c.name, t.s FROM customers c JOIN t "
                "ON c.customer_id = t.customer_id", FRAMES)
    check("a join to a nested query says it was not checked", r["warnings"] == [] and "was not checked" in r["notes"][0], r)
    r = examine("WITH orders AS (SELECT 1 AS customer_id) SELECT * FROM customers c JOIN orders o ON c.customer_id = o.customer_id", FRAMES)
    check("a WITH name that hides a dataset is not mistaken for it", r["warnings"] == [] and r["recount"]["status"] == "not_covered", r)
    r = examine("SELECT * FROM orders o JOIN customers c ON o.customer_id = c.customer_id", FRAMES, large={"orders"})
    check("a very large file: said to be unchecked, and its rows not stated", "very large file" in " ".join(r["notes"])
          and r["tables"][0]["rows"] is None and r["recount"]["status"] == "not_covered", r)
    mixed = {"a": pd.DataFrame({"k": ["1", "2"]}), "b": pd.DataFrame({"k": [1, 2]})}
    r = examine("SELECT * FROM a JOIN b ON a.k = b.k", mixed)
    check("text against number: not checked, and said so", "different kinds of values" in " ".join(r["notes"])
          and "different kinds of values" in r["recount"]["text"], r)

    print("\n== rows shown ==")
    sql = "SELECT * FROM orders ORDER BY amount DESC LIMIT 5"
    check("LIMIT with the real total", examine(sql, FRAMES, total=8)["showing"] == "Showing the first 5 of 8 rows.")
    check("LIMIT without it", examine(sql, FRAMES)["showing"] == "Showing the first 5 rows. The query stops there, so there may be more.")
    check("LIMIT with no order", "in no particular order" in examine("SELECT * FROM orders LIMIT 5", FRAMES)["showing"])
    check("LIMIT that cut nothing", examine("SELECT * FROM orders LIMIT 50", FRAMES)["showing"] is None)
    check("OFFSET", "skips the first 2" in examine("SELECT * FROM orders ORDER BY 1 LIMIT 3 OFFSET 2", FRAMES)["showing"])
    check("a result cut for display", examine("SELECT * FROM orders", FRAMES, shown=3)["showing"] == "Showing the first 3 of 8 rows.")
    q = sr.read_query(code_for("SELECT customer_id, SUM(amount) t FROM orders GROUP BY 1 ORDER BY 2 DESC LIMIT 2"))
    check("the total is counted from the same query without its LIMIT", jc.needs_total(q, 2) and len(run(q.without_limit(), FRAMES)) == 4, q.without_limit())

    print("\n== column profile ==")
    prof = {c["column"]: c for c in examine("SELECT * FROM orders", FRAMES)["columns"]}
    check("empty and distinct values", prof["customer_id"] == {"column": "customer_id", "empty": 2, "distinct": 3}, prof)
    check("values that cannot be compared directly", jc.column_profile(pd.DataFrame({"l": [[1], [1], None]})) == [{"column": "l", "empty": 1, "distinct": 1}])

    print("\n== the recount ==")
    covered = {
        "inner": "SELECT * FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
        "left": "SELECT o.order_id, o.customer_id, c.name FROM orders o LEFT JOIN customers c ON o.customer_id = c.customer_id",
        "right, ordered": "SELECT c.customer_id, o.amount FROM orders o RIGHT JOIN customers c ON o.customer_id = c.customer_id ORDER BY 1",
        "full": "SELECT * FROM orders o FULL JOIN customers c ON o.customer_id = c.customer_id",
        "using": "SELECT * FROM orders JOIN customers USING (customer_id)",
        "three tables": "SELECT o.order_id, c.customer_id, r.region FROM orders o JOIN customers c ON o.customer_id = c.customer_id "
                        "LEFT JOIN regions r ON c.name = r.name",
        "keys not selected": "SELECT o.amount, c.name FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
    }
    frames = {**FRAMES, "regions": pd.DataFrame({"name": ["Asha", "Asha", None], "region": ["N", "S", "E"]})}
    for name, sql in covered.items():
        got = examine(sql, frames)["recount"]
        check(f"{name}: matched", got["status"] == "matched" and got["text"].startswith("Row count matched an independent recount"), got)
    got = examine(covered["inner"], frames)["recount"]["text"]
    check("the key total is named when it was compared", got.endswith(", and so did the total of o.customer_id."), got)
    got = examine(covered["keys not selected"], frames)["recount"]["text"]
    check("... and not claimed when the key is not in the result", got == "Row count matched an independent recount.", got)

    good = run(covered["inner"], frames)
    wrong = good.copy()
    wrong.iloc[0, 1] = 2
    for name, bad in {"a missing row": good.iloc[1:], "an extra row": pd.concat([good, good.iloc[:1]]), "the wrong key": wrong}.items():
        got = examine(covered["inner"], frames, result=bad)["recount"]
        check(f"{name} is caught", got["status"] == "mismatch" and "did NOT match" in got["text"], got)

    uncovered = {
        "groups or totals": "SELECT c.name, COUNT(*) n FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY 1",
        "filters": "SELECT * FROM orders o JOIN customers c ON o.customer_id = c.customer_id WHERE o.amount > 10",
        "only part": "SELECT * FROM orders o JOIN customers c ON o.customer_id = c.customer_id LIMIT 2",
        "removes repeated": "SELECT DISTINCT c.name FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
        "calculates new": "SELECT o.amount * 2 AS d FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
        "several steps": "SELECT * FROM orders o JOIN (SELECT * FROM customers) c ON o.customer_id = c.customer_id",
        "combines several": "SELECT name FROM customers UNION ALL SELECT name FROM regions",
        "more than equal": "SELECT * FROM orders o JOIN customers c ON o.customer_id > c.customer_id",
        "more than equal ": "SELECT * FROM orders o JOIN customers c ON o.customer_id = c.customer_id AND o.amount > 20",
        "more than equal  ": "SELECT * FROM orders o CROSS JOIN customers c",
        "does not join": "SELECT * FROM orders",
        "total without grouping": "SELECT SUM(o.amount) s FROM orders o JOIN customers c ON o.customer_id = c.customer_id",
    }
    for why, sql in uncovered.items():
        got = examine(sql, frames)["recount"]
        words = "groups or totals" if why.startswith("total") else why.strip()
        check(f"not covered, with the reason: {words}", got["status"] == "not_covered" and words in got["text"]
              and got["text"].startswith("Not cross-checked") and "matched" not in got["text"], got)
    got = jc.build_check(None, FRAMES, set(), good, len(good))
    check("a query that cannot be read: facts only, nothing claimed", got["recount"]["status"] == "not_covered"
          and got["warnings"] == [] and got["resultRows"] == len(good) and got["showing"] is None, got)

    print("\n== random joins ==")
    rng, bad, matched = random.Random(7), [], 0
    for n in range(300):
        def table(extra):
            size = rng.randint(0, 12)
            kind = rng.choice(["int", "float", "text"]) if extra is None else extra
            keys = [rng.choice([1, 2, 3, 4, None]) for _ in range(size)]
            col = {"int": pd.Series([k or 0 for k in keys], dtype="int64"), "float": pd.Series(keys, dtype="float64"),
                   "text": pd.Series([None if k is None else f"k{k}" for k in keys], dtype=object)}[kind]
            return pd.DataFrame({"k": col, "j": pd.Series([rng.choice([1, 2]) for _ in range(size)], dtype="int64"),
                                 "v": pd.Series(range(size), dtype="int64")}), kind
        a, kind = table(None)
        b, _ = table("text" if kind == "text" else rng.choice(["int", "float"]))
        how = rng.choice(["JOIN", "LEFT JOIN", "RIGHT JOIN", "FULL JOIN"])
        on = rng.choice(["a.k = b.k", "a.k = b.k AND a.j = b.j", "b.k = a.k"])
        sql = f"SELECT {rng.choice(['*', 'a.k, b.v', 'b.k, a.v', 'a.v, b.v', 'b.*, a.k'])} FROM a {how} b ON {on}"
        tables = {"a": a, "b": b}
        if any(len(t) == 0 for t in tables.values()) and kind == "text":
            continue                            # an empty text column has no type for the database to compare
        got = examine(sql, tables)["recount"]
        matched += got["status"] == "matched"
        if got["status"] != "matched":
            bad.append((n, sql, got["text"]))
    check(f"the recount agreed with DuckDB on all {matched} random joins", matched > 250 and not bad, bad[:3])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
