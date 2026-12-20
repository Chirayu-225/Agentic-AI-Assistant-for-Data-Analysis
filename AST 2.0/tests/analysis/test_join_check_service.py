"""
test_join_check_service.py - the Join check from the question to the page: real cleaning, real sandbox, a stubbed model.

  * the check arrives with the answer, and a LIMIT shows the real total, counted in the sandbox
  * a failing check never costs the user the answer
  * the page shows the counts, warnings, reasons and column table, and says "matched" only for a real match

Run from the "AST 2.0" folder:   python -m tests.analysis.test_join_check_service     (no model, no network)
"""
import json
import os
import shutil
import subprocess
import tempfile

os.environ["AUDIT_LOG_PATH"] = os.path.join(tempfile.mkdtemp(prefix="join_check_"), "audit.jsonl")

FAIL = []
HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.normpath(os.path.join(HERE, "..", "..", "..", "AST NextJS"))
ORDERS = b"order_id,customer_id,amount\n" + b"".join(f"{100 + i},C{i % 5},{i * 10}\n".encode() for i in range(1, 13)) + b"200,C9,5\n201,,7\n"
CUSTOMERS = b"customer_id,name\nC0,Asha\nC1,Ben\nC2,Chen\nC3,Dev\nC4,Esi\nC7,Fay\n"
DATASETS = [{"alias": "orders", "csv_bytes": ORDERS, "filename": "orders.csv"},
            {"alias": "customers", "csv_bytes": CUSTOMERS, "filename": "customers.csv"}]

HARNESS = r"""
const fs = require("fs"), path = require("path"), { createRequire } = require("module");
const web = process.argv[2], checks = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript"), React = webRequire("react"), { renderToStaticMarkup } = webRequire("react-dom/server");
const out = ts.transpileModule(fs.readFileSync(path.join(web, "components/JoinCheck.tsx"), "utf8"), { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
const mod = { exports: {} };
new Function("require", "module", "exports", out)(webRequire, mod, mod.exports);
const text = (check) => renderToStaticMarkup(React.createElement(mod.exports.default, { check })).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
process.stdout.write(JSON.stringify(checks.map(text)));
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    from analysis import join_check, multi_table_service as mt, query_engine

    def ask(sql):
        reply = f'REASONING: join them.\n\n```python\nresult = con.sql("""\n{sql}\n""").df()\n```'
        query_engine.llm_with_fallback = lambda *a, **k: reply
        return mt.run_multi_table_query(DATASETS, "q", "s1")

    join = "FROM orders o JOIN customers c ON o.customer_id = c.customer_id"
    pure = ask(f"SELECT * {join}")
    c = pure.get("joinCheck") or {}
    check("the check comes with the answer", pure["success"] and c["resultRows"] == 12 and pure["rowCount"] == 12, str(pure)[:300])
    text = " | ".join(c["warnings"])
    check("unmatched rows and empty keys are found in the uploaded files", "1 row in orders has no match in customers" in text
          and "1 row in orders has an empty customer_id" in text and "1 row in customers has no match in orders" in text, text)
    check("a pure join is recounted", c["recount"]["status"] == "matched", c["recount"])
    check("every row is shown, so nothing is said about it", c["showing"] is None, c["showing"])

    top = ask(f"SELECT c.name, SUM(o.amount) AS total {join} GROUP BY 1 ORDER BY 2 DESC LIMIT 2")
    c = top["joinCheck"]
    check("LIMIT: the real total is counted", c["showing"] == "Showing the first 2 of 5 rows." and top["rowCount"] == 2, c)
    check("a grouped query says it is not cross-checked, and why", c["recount"]["status"] == "not_covered"
          and "groups or totals" in c["recount"]["text"], c["recount"])

    real = join_check.build_check
    join_check.build_check = lambda *a, **k: 1 / 0
    broken = ask(f"SELECT * {join}")
    join_check.build_check = real
    check("a failing check leaves the answer alone", broken["success"] and broken["rowCount"] == 12 and "joinCheck" not in broken, str(broken)[:200])

    node = shutil.which("node")
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules", "react-dom")):
        print("SKIP page - needs Node and the web app's node_modules")
    else:
        tmp = tempfile.mkdtemp(prefix="join_check_page_")
        mismatch = {**pure["joinCheck"], "recount": {"status": "mismatch", "text": "Row count did NOT match an independent recount."},
                    "tables": [{"table": "big", "rows": None}]}
        for name, body in (("h.cjs", HARNESS), ("c.json", json.dumps([pure["joinCheck"], top["joinCheck"], mismatch, None]))):
            with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                f.write(body)
        r = subprocess.run([node, os.path.join(tmp, "h.cjs"), WEB, os.path.join(tmp, "c.json")], capture_output=True, text=True,
                           encoding="utf-8", timeout=120)
        a, b, m, none = json.loads(r.stdout) if r.returncode == 0 else ("", "", "", "x")
        check("page: counts, warnings and the column table", "orders 14 · customers 6" in a and "rows in the result: 12" in a
              and "has no match" in a and "distinct" in a, a or r.stderr[-500:])
        check("page: a match is shown as a match, without the BETA tag", "✓ Row count matched an independent recount" in a and "BETA" not in a, a)
        check("page: an uncovered query keeps the BETA tag and its reason", "BETA Not cross-checked" in b and "✓" not in b, b)
        check("page: a mismatch is a warning", "⚠ Row count did NOT match" in m and "✓" not in m and "very large" in m, m)
        check("page: nothing without a check", none == "", none)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
