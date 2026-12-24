"""
test_report_views.py - the web app's report views, rendered from their real TypeScript.

The web app has no test runner, so Node transpiles the components with the app's own "typescript" package and renders
them with react-dom/server (the same pattern as tests/security/test_access_gate.py). Offline; skips when the web app,
Node or its node_modules are not there.

Checked:
  * cleaning report: grouped by column, warnings first, the rest folded after 5 lines, and the counts after the user's own choices
  * a failed chart: its title, "This chart could not be drawn." and a "Redo analysis" button, with no error text and
    no code; after the redo limit the button is gone; a drawn chart is unchanged
  * badge tooltips say what was checked and what is not proven

Run from the "AST 2.0" folder:   python -m tests.frontend.test_report_views
"""
import json
import os
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.normpath(os.path.join(HERE, "..", "..", "..", "AST NextJS"))

HARNESS = r"""
const fs = require("fs");
const path = require("path");
const { createRequire } = require("module");
const web = process.argv[2];
const webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript");
const React = webRequire("react");
const { renderToStaticMarkup } = webRequire("react-dom/server");

const h = React.createElement;
const STUBS = {
  "@/components/FallbackNotice": { default: () => null },
  "@/components/SaveNote": { default: () => null },
  "@/components/ShowWork": { default: ({ code }) => (code ? h("pre", null, "CODE:" + code) : null) },
  "@/components/MiniMarkdown": { default: ({ text }) => h("p", null, text) },
  "@/components/ResultDisplay": { Plot: () => h("div", { "data-plot": "1" }), themeTraces: (d) => d, themedLayout: (l) => l },
  "@/lib/theme": { useChartTheme: () => ({ colors: [], font: "#000" }) },
};

function load(rel) {
  const out = ts.transpileModule(fs.readFileSync(path.join(web, rel), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const mod = { exports: {} };
  const req = (n) => {
    if (n in STUBS) return STUBS[n];
    if (n.startsWith("@/lib/")) return load(n.replace("@/", "") + ".ts");
    if (n.startsWith("@/components/")) return load(n.replace("@/", "") + ".tsx");
    return webRequire(n);
  };
  new Function("require", "module", "exports", out)(req, mod, mod.exports);
  return mod.exports;
}

const cleanMod = load("components/CleaningReport.tsx");
const autoMod = load("components/AutoAnalyzeReport.tsx");
const tips = load("lib/checkTooltips.ts");

const actions = [
  { columns: ["notes"], text: "dropped: every value was empty", rows: 200, warn: false, kind: "other" },
  { columns: ["order_date"], text: "read as dates", rows: 200, warn: false, kind: "other" },
  { columns: ["a"], text: "read as numbers", rows: 10, warn: false, kind: "other" },
  { columns: ["b"], text: "read as numbers", rows: 10, warn: false, kind: "other" },
  { columns: ["c"], text: "read as numbers", rows: 10, warn: false, kind: "other" },
  { columns: ["d"], text: "read as numbers", rows: 10, warn: false, kind: "other" },
  { columns: ["state"], text: "40 missing values left blank by this step", rows: 40, warn: true, kind: "missing" },
  { columns: ["amount"], text: "20 missing values left blank by this step", rows: 20, warn: true, kind: "missing" },
];
const cleanReport = { success: true, filename: "orders.csv", log: [], actions,
  before: { rows: 200, columns: 9, nullValues: 260 }, after: { rows: 200, columns: 8, nullValues: 60 } };
const groupsBefore = cleanMod.groupActions(actions);
const cleanHtml = renderToStaticMarkup(h(cleanMod.default, { report: cleanReport }));
const liveHtml = renderToStaticMarkup(h(cleanMod.default, { report: cleanReport, live: { rows: 185, nullValues: 43, events: ["Removed 15 duplicate rows"] } }));

function auto(chart) {
  return renderToStaticMarkup(h(autoMod.default, {
    report: { success: true, filename: "orders.csv", insights: [{ finding: "F", action: "A" }], charts: [chart] },
    fileUrl: "local://x", filename: "orders.csv",
  }));
}
const failed = { title: "Unit Price vs Order Amount", why: "1", resultType: "error", resultData: null,
                 error: "ValueError: Invalid element(s) received for the 'data' property", code: "SECRET-CODE",
                 failed: true, spec: "scatter" };
const failedHtml = auto(failed);
const gaveUpHtml = auto({ ...failed, limitReached: true });
const drawnHtml = auto({ title: "Revenue by Region", why: "1", resultType: "chart", resultData: { data: [], layout: {} },
                         code: "fig = px.bar(df)" });

process.stdout.write(JSON.stringify({
  groupKeysBefore: groupsBefore.map((g) => g.key), cleanHtml, liveHtml,
  failedHtml, gaveUpHtml, drawnHtml, chartFailedOld: autoMod.chartFailed({ resultType: "error", resultData: null }),
  tips, basisCross: tips.basisTooltip("Computed from a validated query plan, run as parameterised SQL and cross-checked by an independent second computation"),
  basisNot: tips.basisTooltip("Computed from a validated query plan, run as parameterised SQL. NOT cross-checked: x"),
}));
"""

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    node = shutil.which("node")
    if not os.path.exists(os.path.join(WEB, "components", "CleaningReport.tsx")):
        print("SKIP - the web app is not next to the Python service in this checkout")
        return
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules", "react-dom")):
        print("SKIP - needs Node and the web app's node_modules (npm install)")
        return
    r = subprocess.run([node, "-", WEB], input=HARNESS, capture_output=True, text=True, encoding="utf-8", timeout=120)
    check("the views render under Node", r.returncode == 0, r.stderr[-2000:])
    if r.returncode != 0:
        raise SystemExit(1)
    o = json.loads(r.stdout)

    # cleaning report
    keys = o["groupKeysBefore"]
    check("cleaning: grouped by column, warnings first", keys[:2] == ["state", "amount"], str(keys))
    ch = o["cleanHtml"]
    check("cleaning: the dropped column is named", ">notes<" in ch and "dropped: every value was empty" in ch)
    folded = ch[ch.find("<details"):] if "<details" in ch else ""
    check("cleaning: after 5 lines the rest is folded (warnings stay visible)",
          "SHOW" in folded and "MORE" in folded and ">d<" in folded and ">amount<" not in folded, folded[:300])
    check("cleaning: the null count of this step", ">60<" in ch)
    lv = o["liveHtml"]
    check("cleaning: after the user removed repeated rows, the counts are the new ones, with a line that says why", ">185<" in lv and ">43<" in lv and "Removed 15 duplicate rows" in lv and ">60<" not in lv)

    # failed chart
    f = o["failedHtml"]
    check("failed chart: title, one line and a Redo button",
          "Unit Price vs Order Amount" in f and "This chart could not be drawn." in f and "Redo analysis" in f)
    check("failed chart: no error text and no code",
          "Invalid element" not in f and "ValueError" not in f and "SECRET-CODE" not in f and "CODE:" not in f, f[-600:])
    check("failed chart: no red error box", "danger" not in f[f.find("failed-chart"):])
    g = o["gaveUpHtml"]
    check("after the redo limit: the chat hint and no button",
          "Could not be drawn. Try asking for this chart in the chat." in g and "Redo analysis" not in g)
    d = o["drawnHtml"]
    check("a drawn chart is unchanged (chart and its code)", 'data-plot="1"' in d and "CODE:fig = px.bar(df)" in d
          and "Redo analysis" not in d)
    check("an older failed chart (no 'failed' flag) also gets the neutral card", o["chartFailedOld"] is True)

    # badge tooltips
    t = o["tips"]["CHECK_TOOLTIPS"]
    check("tooltips: each says what was checked and what is not proven",
          all(("Checked:" in v and "Not proven:" in v) for k, v in t.items() if k != "notCrossChecked"), str(t))
    check("tooltips: the cross-checked basis gets the DuckDB vs pandas tooltip", "DuckDB" in o["basisCross"] and "pandas" in o["basisCross"])
    check("tooltips: a NOT cross-checked basis does not", "DuckDB" not in o["basisNot"])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
