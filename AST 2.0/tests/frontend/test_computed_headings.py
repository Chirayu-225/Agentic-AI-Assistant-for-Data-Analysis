"""
test_computed_headings.py - the heading over the code in "How this was computed" says how the answer was really computed.

Checked:
  * the backend reports the method the heading is picked from: query_plan, generated_python, shortcut
  * rendered from the web app's real TypeScript with the panel open, on the success and the failure path:
      query plan -> validated query plan (no "sandbox"); generated code -> run in sandbox; fixed code -> says no model
  * no method, or an unknown one -> "HOW THIS WAS COMPUTED", never "sandbox"
  * Join Datasets (model-written SQL) and Auto-Analyze (model-written Python), which run it in the sandbox, say so

No model calls: the model is a stub. The rendering part skips when the web app, Node or its node_modules are not there.
Run from the "AST 2.0" folder:   python -m tests.frontend.test_computed_headings
"""
import json
import os
import shutil
import subprocess
import tempfile

os.environ["AUDIT_LOG_PATH"] = os.path.join(tempfile.mkdtemp(prefix="headings_"), "audit.jsonl")
os.environ.pop("AST_QUERY_PLAN", None)

import pandas as pd

from analysis import analysis_service as svc
from analysis import query_engine as qe

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.normpath(os.path.join(HERE, "..", "..", "..", "AST NextJS"))

PLAN = "COMPUTED FROM A VALIDATED QUERY PLAN (DUCKDB SQL)"
PYTHON = "CODE RUN IN SANDBOX"
SQL = "SQL RUN IN SANDBOX"
FIXED = "FIXED BUILT-IN CODE, NO AI MODEL (RUN IN SANDBOX)"
NEUTRAL = "HOW THIS WAS COMPUTED"
HEADINGS = {"query_plan": PLAN, "generated_python": PYTHON, "generated_sql": SQL, "shortcut": FIXED,
            None: NEUTRAL, "": NEUTRAL, "something_new": NEUTRAL, "toString": NEUTRAL}

HARNESS = r"""
const fs = require("fs");
const path = require("path");
const { createRequire } = require("module");
const web = process.argv[2];
const methods = JSON.parse(process.argv[3]);
const webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript");
const React = webRequire("react");
const { renderToStaticMarkup } = webRequire("react-dom/server");

function load(rel, reacts = {}) {
  const out = ts.transpileModule(fs.readFileSync(path.join(web, rel), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const mod = { exports: {} };
  const req = (n) => {
    if (n.startsWith("@/lib/")) return load(n.replace("@/", "") + (fs.existsSync(path.join(web, n.slice(2) + ".ts")) ? ".ts" : ".tsx"));
    if (n.startsWith("@/components/")) return load(n.replace("@/", "") + ".tsx");
    // the panel is collapsed until clicked; open it so its heading is in the rendered page
    if (n === "react" && reacts[rel]) return reacts[rel];
    if (n === "react" && rel.endsWith("ShowWork.tsx")) return { ...React, useState: (v) => [v === false ? true : v, () => {}] };
    return webRequire(n);
  };
  new Function("require", "module", "exports", out)(req, mod, mod.exports);
  return mod.exports;
}

const Display = load("components/ResultDisplay.tsx").default;
const render = (result) => renderToStaticMarkup(React.createElement(Display, { result }));
const results = methods.map((method) => {
  const base = { code: "SELECT 1", ...(method === null ? {} : { method }) };
  return {
    ok: render({ ...base, success: true, resultType: "scalar", resultData: 1 }),
    failed: render({ ...base, success: false, resultType: "error", resultData: null, error: "no" }),
  };
});

const blank = {
  one: render({ success: true, method: "query_plan", basis: "b", resultType: "scalar", resultData: null, rowsAnalyzed: 2400 }),
  table: render({ success: true, method: "query_plan", basis: "b", resultType: "table", resultData: [{ region: null, total: 0 }], rowsAnalyzed: 2400,
    remarks: ["Showing the first 1,000 of 1,200 rows.", "1 more row has the same value."] }),
};

// Join Datasets keeps its answer in its own state: the fifth useState there is `result`.
function renderJoin(answer) {
  let calls = 0;
  const react = { ...React, useState: (v) => (++calls === 5 ? [answer, () => {}] : React.useState(v)) };
  const Tab = load("components/MultiTableTab.tsx", { "components/MultiTableTab.tsx": react }).default;
  return renderToStaticMarkup(React.createElement(Tab));
}
const join = {
  ok: renderJoin({ success: true, code: "SELECT 1", resultData: [{ a: 1 }], rowCount: 1 }),
  failed: renderJoin({ success: false, code: "SELECT 1", error: "no" }),
};

const Report = load("components/AutoAnalyzeReport.tsx").default;
const auto = renderToStaticMarkup(React.createElement(Report, { fileUrl: "local://x", filename: "a.csv", report: {
  success: true, filename: "a.csv",
  insights: [{ finding: "f", action: "a", question: "q", code: "result = 1", evidence: "1", verified: true }],
  charts: [{ title: "t", why: "w", resultType: "chart", resultData: { data: [], layout: {} }, code: "fig = 1" }],
} }));
process.stdout.write(JSON.stringify({ results, join, auto, blank }));
"""

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def backend_methods():
    df = pd.DataFrame({"region": ["North", "South", "North"], "revenue": [100, 250, 50]})
    original = qe.llm_with_fallback

    def ask(question, reply):
        calls = []
        qe.llm_with_fallback = lambda *a, **k: calls.append(1) or reply
        return svc.run_analysis_from_cleaned_df(df, question, "s"), len(calls)

    try:
        r, n = ask("revenue per region, largest first", json.dumps(
            {"group_by": ["region"], "select": [{"column": "region"}, {"agg": "sum", "column": "revenue", "as": "total"}]}))
        check("backend: a query plan answer says query_plan", r.get("success") and r.get("method") == "query_plan", str(r)[:300])
        r, n = ask("total revenue", "unused")
        check("backend: a fixed-code answer says shortcut, with no model call",
              r.get("success") and r.get("method") == "shortcut" and n == 0, f"{n} {str(r)[:300]}")
        os.environ["AST_QUERY_PLAN"] = "0"
        r, n = ask("revenue per region, largest first", "```python\nresult = df.groupby('region')['revenue'].sum()\n```")
        check("backend: a generated-code answer says generated_python",
              r.get("success") and r.get("method") == "generated_python", str(r)[:300])
    finally:
        os.environ.pop("AST_QUERY_PLAN", None)
        qe.llm_with_fallback = original


def main():
    backend_methods()

    node = shutil.which("node")
    if not os.path.exists(os.path.join(WEB, "components", "ShowWork.tsx")):
        print("SKIP - the web app is not next to the Python service in this checkout")
    elif not node or not os.path.isdir(os.path.join(WEB, "node_modules", "react-dom")):
        print("SKIP - needs Node and the web app's node_modules (npm install)")
    else:
        r = subprocess.run([node, "-", WEB, json.dumps(list(HEADINGS))], input=HARNESS, capture_output=True,
                           text=True, encoding="utf-8", timeout=120)
        check("the result view renders under Node", r.returncode == 0, r.stderr[-2000:])
        if r.returncode == 0:
            out = json.loads(r.stdout)
            for (method, heading), views in zip(HEADINGS.items(), out["results"]):
                for path, html in views.items():
                    others = [h for h in (PLAN, PYTHON, SQL, FIXED) if h != heading and f">{h}<" in html]
                    check(f"{method!r} ({path}): heading is {heading!r}",
                          f">{heading}<" in html and not others and "SELECT 1" in html, html[-500:])

            one, table = out["blank"]["one"], out["blank"]["table"]
            check("a result without a value says so, and never “null”", "no value" in one and "no value" in table and "null" not in one + table and ">0<" in table, table[-900:])
            check("what has to be said stands under the table", "Showing the first 1,000 of 1,200 rows." in table and "1 more row has the same value." in table, table[-900:])
            check("the number of rows beside the basis is the one of the table that was read", "the table has 2,400 rows" in table, table[:900])
            join = out["join"]
            check("Join Datasets view: the SQL is headed as run in the sandbox, success and failure",
                  all(f">{SQL}<" in h and f">{NEUTRAL}<" not in h and "SELECT 1" in h for h in join.values()),
                  str({k: h[-300:] for k, h in join.items()}))
            auto = out["auto"]
            check("Auto-Analyze view: finding code and chart code are headed as run in the sandbox",
                  auto.count(f">{PYTHON}<") == 2 and f">{NEUTRAL}<" not in auto and "result = 1" in auto
                  and "fig = 1" in auto, auto[-600:])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
