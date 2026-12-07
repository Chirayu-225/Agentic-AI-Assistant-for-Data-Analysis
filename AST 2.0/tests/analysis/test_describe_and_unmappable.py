"""
test_describe_and_unmappable.py - "What is the dataset about?" is answered from the data, not by a stand-in
computation; bare counts are not given invented names; questions that cannot be calculated say so.

Run from the "AST 2.0" folder:   python -m tests.analysis.test_describe_and_unmappable

No model and no key: the model is a stub that records whether it was called.
"""
import csv
import glob
import json
import os
import tempfile

os.environ["AUDIT_LOG_PATH"] = os.path.join(tempfile.mkdtemp(prefix="describe_"), "audit.jsonl")
os.environ.pop("AST_QUERY_PLAN", None)

import pandas as pd

from analysis import analysis_service as svc
from analysis import answer_guard
from analysis import dataset_profile as dp
from analysis import query_engine as qe

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FAIL = []

DESCRIBE = [
    "What is the dataset about?", "what is this dataset about", "What's this data about?", "What is the data?",
    "What is this about?", "describe the data", "Describe this dataset.", "Can you describe the file?",
    "summarise this", "Summarize the data please", "give me an overview", "Give me a summary of this dataset",
    "overview", "tell me about this data", "what columns are there", "What columns are there?",
    "which fields does this file have?", "list the columns", "what is in this file", "what does this data contain?",
]
NOT_DESCRIBE = [
    "total revenue by region", "summarise revenue by region", "describe the trend in revenue",
    "give me a summary of sales by product", "what is the average revenue?", "how many rows are there",
    "how many columns are there", "what is the total of the revenue column", "which region has the most orders",
    "show me the data for West", "overview of revenue in March", "what is the data type of revenue",
]


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def make_df():
    return pd.DataFrame({
        "region": ["North", "South", "North", "East", None, "South"],
        "product": ["Tablet", "Phone", "Phone", "Laptop", "Tablet", "Laptop"],
        "revenue": [100, 250, 50, 75, 25, 300],
        "sold_on": pd.to_datetime(["2024-01-05", "2024-02-01", "2024-02-09", "2024-03-01", "2024-03-02", "2024-04-30"]),
    })


class Model:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), 0

    def __call__(self, prompt, temperature=0.1, session_id="", **kw):
        self.calls += 1
        return self.replies[min(self.calls, len(self.replies)) - 1]


def ask(question, *replies, df=None):
    model = Model(*(replies or ('{"unsupported": true}',)))
    qe.llm_with_fallback = model
    return svc.run_analysis_from_cleaned_df(make_df() if df is None else df, question, "s"), model


def plan(*select, **extra):
    return json.dumps({"select": list(select), **extra})


COUNT_AS_ORDERS = plan({"agg": "count", "column": None, "as": "total_orders"})


def main():
    original = qe.llm_with_fallback
    try:
        print("PART 1 - describe questions get the profile, with no model call")
        for q in DESCRIBE:
            r, model = ask(q, COUNT_AS_ORDERS)
            check(f"profile: {q!r}", r.get("method") == "profile" and model.calls == 0, f"{r.get('method')} calls={model.calls}")
        for q in NOT_DESCRIBE:
            check(f"not a describe question: {q!r}", not dp.is_describe_question(q))
        asked = []
        for path in glob.glob(os.path.join(HERE, "eval_data", "**", "*questions.csv"), recursive=True):
            with open(path, encoding="utf-8-sig", newline="") as fh:
                asked += [row.get("question", "") for row in csv.DictReader(fh)]
        check("no recorded eval question is taken away from the planner",
              len(asked) > 40 and not [q for q in asked if dp.is_describe_question(q)],
              [q for q in asked if dp.is_describe_question(q)] or len(asked))

        print("\nPART 2 - the profile contains only facts from the data")
        df = make_df()
        r, _ = ask("What is the dataset about?")
        rows = {x["column"]: x for x in r["resultData"]}
        check("one line per column, in order", [x["column"] for x in r["resultData"]] == list(df.columns))
        check("types are read from the table",
              [rows[c]["type"] for c in df.columns] == ["text", "text", "whole number", "date"])
        check("null counts match", all(rows[c]["missing"] == int(df[c].isna().sum()) for c in df.columns))
        values = {c: {str(v.date()) if isinstance(v, pd.Timestamp) else str(v) for v in df[c].dropna()} for c in df.columns}
        check("every sample value is a real value of that column",
              all(set(rows[c]["sample_values"].split(", ")) <= values[c] and rows[c]["sample_values"] for c in df.columns))
        check("the description is assembled from those facts only", r["description"] == (
            "This table has 6 rows and 4 columns. Number columns: revenue. Text columns: region, product. "
            "Date columns: sold_on. sold_on runs from 2024-01-05 to 2024-04-30. Missing values: region (1)."), r["description"])
        check("the row count is reported", r["rowsAnalyzed"] == 6)
        check("it says it is a profile, not a cross-checked computation",
              "profile of the data" in r["basis"] and "Not a cross-checked" in r["basis"])
        check("it carries no verification result, plan or code", not {"verification", "plan", "sql", "code"} & set(r))
        big = dp.profile_large_csv(df.to_csv(index=False).encode(), ",")
        check("the large-file profile agrees on rows, columns and null counts",
              big["rowsAnalyzed"] == 6 and [(x["column"], x["missing"]) for x in big["resultData"]]
              == [(x["column"], x["missing"]) for x in r["resultData"]])
        old = dp._CHUNK_ROWS
        dp._CHUNK_ROWS = 2
        try:
            pieces = dp.profile_large_csv(df.to_csv(index=False).encode(), ",")
        finally:
            dp._CHUNK_ROWS = old
        check("... also when read in several pieces", pieces["resultData"] == big["resultData"])

        print("\nPART 3 - ordinary questions still go to the planner")
        good = plan({"column": "region"}, {"agg": "sum", "column": "revenue", "as": "total_revenue"}, group_by=["region"])
        r, model = ask("total revenue by region", good)
        check("an aggregate question is planned and cross-checked",
              r.get("method") == "query_plan" and model.calls == 1 and "cross-checked by" in r["basis"], str(r)[:200])
        check("a name made of the question and column words is kept", "total_revenue" in r["resultData"][0])

        print("\nPART 4 - honest column names")
        for q, reply in (("how many are there?", COUNT_AS_ORDERS),
                         ("count them", plan({"agg": "count", "column": None})),
                         ("number of entries", plan({"agg": "count", "column": None, "as": "total_customers"}))):
            r, _ = ask(q, reply)
            check(f"bare count for {q!r} is row_count", list((r.get("resultData") or [{}])[0]) == ["row_count"], str(r)[:200])
        check("... and the SQL says so too", 'AS "row_count"' in r["sql"] and "total_customers" not in json.dumps(r["plan"]))
        r, _ = ask("how many orders are there?", COUNT_AS_ORDERS)
        check("the user's own word is allowed", list(r["resultData"][0]) == ["total_orders"], str(r)[:200])
        orders = make_df().rename(columns={"product": "order_ref"})
        r, _ = ask("how many are there?", COUNT_AS_ORDERS, df=orders)
        check("a column called order_ref does not make a bare row count 'orders'", list(r["resultData"][0]) == ["row_count"])
        r, _ = ask("total revenue by region", plan(
            {"column": "region"}, {"agg": "sum", "column": "revenue", "as": "profit_margin"},
            group_by=["region"], order_by=[{"by": "profit_margin", "dir": "desc"}]))
        check("an invented business term is replaced, and ordering follows",
              r.get("success") is True and list(r["resultData"][0]) == ["region", "sum_revenue"]
              and r["resultData"][0]["sum_revenue"] == 550, str(r)[:200])

        print("\nPART 5 - what cannot be calculated says so, with suggestions")
        everything = plan(*({"column": c} for c in make_df().columns))
        for label, q, replies in (
            ("a row count offered for an unrelated question", "is this any good?", (COUNT_AS_ORDERS,)),
            ("every row offered for an unrelated question", "why is the sky blue?", (everything,)),
            ("plan unsupported, code returns the row count", "what should we do next?", ('{"unsupported": true}', "result = len(df)")),
            ("plan unsupported, code returns the whole table", "what should we do next?", ('{"unsupported": true}', "result = df")),
            ("plan unsupported, code fails", "predict next year", ('{"unsupported": true}', "result = df['nope'].sum()")),
        ):
            r, _ = ask(q, *replies)
            check(f"{label}: not answered", r.get("unmappable") is True and r.get("success") is False
                  and r.get("resultData") is None and "couldn't turn that into a calculation" in r.get("error", ""), str(r)[:200])
        s = r["suggestions"]
        check("two or three suggestions, built from the real column names",
              2 <= len(s) <= 3 and "What is the total revenue by region?" in s and all(x in r["error"] for x in s), s)
        check("no cross-check is claimed", "verification" not in r and "cross-checked" not in json.dumps(r))
        for q in s:
            check(f"a suggestion is not itself refused as a describe/stand-in: {q!r}",
                  not dp.is_describe_question(q))
        check("a table with no usable columns still gets two suggestions",
              len(answer_guard.suggest_questions(pd.DataFrame({"note": ["a"]}))) >= 2)

        print("\nPART 6 - requests that do ask for rows or a count are still answered")
        for q, reply in (("show all the rows", everything), ("list region and product",
                         plan({"column": "region"}, {"column": "product"})),
                         ("how many records do we have?", plan({"agg": "count", "column": None, "as": "n"}))):
            r, _ = ask(q, reply)
            check(f"answered: {q!r}", r.get("success") is True and r.get("method") == "query_plan", str(r)[:200])
    finally:
        qe.llm_with_fallback = original

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
