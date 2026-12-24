"""
test_report_views.py - the web app's report views, rendered from their real TypeScript.

The web app has no test runner, so Node transpiles the components with the app's own "typescript" package and renders
them with react-dom/server (the same pattern as tests/security/test_access_gate.py). Offline; skips when the web app,
Node or its node_modules are not there.

Checked:
  * Data Quality Agent report: one line of counts, "saved as a new version" once, a Column | What changed | Rows table,
    flag columns as chips with a tooltip, the long text inside a closed Details section
  * cleaning report: grouped by column, warnings first, the rest folded after 5 lines, and a column the agent filled
    shows the count after cleaning instead of "left blank"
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

const agentMod = load("components/CleaningAgentReport.tsx");
const cleanMod = load("components/CleaningReport.tsx");
const autoMod = load("components/AutoAnalyzeReport.tsx");
const tips = load("lib/checkTooltips.ts");

const summary = {
  repaired: 58, filled: 68, duplicatesRemoved: 15, flagColumns: 1, saved: true, missingLeft: 6,
  columns: [
    { column: "order_date", change: "6 future dates blanked", rows: 6 },
    { column: "discount_pct", change: "30 whole numbers rescaled to %", rows: 30 },
  ],
  reported: [{ column: "quantity", text: "2 value(s) in 'quantity' are negative. Nothing was changed.", rows: 2 }], failedChecks: ["units"],
  flags: [{ column: "amount_was_blank", meaning: "Added by the agent (amount was blank). Marks 20 of 200 rows." }],
  details: [{ column: "order_date", text: "LONG-EVIDENCE 6 dates are after today. Examples: 2099-05-01 → blank." }],
};
const agentReport = {
  success: true, agentUsed: true, filename: "orders.csv", summary,
  message: "Repaired 58 values (...). Filled 68 missing values, saved as a new version and used for your questions.",
  defects: [{ column: "state", type: "missing_values", evidence: "DEFECT-EVIDENCE", action: "look" }],
  reasoning: ["- REASONING-LINE"], reverted: [], fill: { filled: [], skipped: [], totalFilled: 68 },
};
const agentHtml = renderToStaticMarkup(h(agentMod.default, { report: agentReport }));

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
const groupsBefore = cleanMod.groupActions(actions, null);
const agentBlanks = { missingNow: { state: 0, amount: 5 }, filled: { state: { count: 40, how: "from rows with the same city" } } };
const groupsAfter = cleanMod.groupActions(actions, agentBlanks);
const cleanHtml = renderToStaticMarkup(h(cleanMod.default, { report: cleanReport, agent: agentBlanks }));

// the agent left 5 'amount' and 7 'segment' blanks; the user then chose "Unknown" for 'segment'
const fillActions = [{ columns: ["segment"], text: "x", rows: 7, warn: true, kind: "missing" }];
const fillAgent = { missingNow: { segment: 7, amount: 5 }, filled: {} };
const live = { rows: 200, nullValues: 5, events: [], missingNow: { segment: 0, amount: 5 },
  filled: [{ column: "segment", count: 7, method: "text", value: "Unknown" }] };
const afterFill = cleanMod.groupActions(fillActions, cleanMod.withUserFills(fillAgent, live))[0].items[0];
const fillHtml = renderToStaticMarkup(h(cleanMod.default, {
  report: { ...cleanReport, actions: fillActions }, agent: fillAgent, live }));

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
  summaryLine: agentMod.summaryLine(summary), agentHtml,
  groupKeysBefore: groupsBefore.map((g) => g.key), groupsAfter, cleanHtml,
  failedHtml, gaveUpHtml, drawnHtml, afterFill, fillHtml, chartFailedOld: autoMod.chartFailed({ resultType: "error", resultData: null }),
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

    # Data Quality Agent report
    line = o["summaryLine"]
    check("agent: the counts line", line == "58 values repaired · 68 missing values filled · 15 duplicates removed · "
          "1 flag column added · saved as a new version", line)
    html = o["agentHtml"]
    check("agent: 'saved as a new version' appears once", html.count("saved as a new version") == 1, str(html.count("saved as a new version")))
    check("agent: the old paragraph is not shown", "Repaired 58 values (...)" not in html)
    check("agent: a Column | What changed | Rows table",
          all(x in html for x in ("COLUMN", "WHAT CHANGED", "ROWS AFFECTED", "6 future dates blanked", ">30<")))
    check("agent: the flag column is a chip with its meaning as a tooltip",
          'title="Added by the agent (amount was blank). Marks 20 of 200 rows."' in html and ">amount_was_blank<" in html)
    check("agent: what was found and left alone is shown, and so is a check that crashed",
          "FOUND, NOT CHANGED" in html and "are negative. Nothing was changed." in html and "could not run: " in html and "units" in html)
    details = html[html.find("<details"):]
    check("agent: evidence, defects and method are inside a closed Details section",
          "<details" in html and "<details open" not in html
          and all(x in details for x in ("LONG-EVIDENCE", "DEFECT-EVIDENCE", "REASONING-LINE"))
          and "LONG-EVIDENCE" not in html[:html.find("<details")])

    # cleaning report
    keys = o["groupKeysBefore"]
    check("cleaning: grouped by column, warnings first", keys[:2] == ["state", "amount"], str(keys))
    after = {g["key"]: g["items"][0] for g in o["groupsAfter"]}
    check("cleaning: a column the agent filled shows counts after cleaning, not 'left blank'",
          "40 filled by the Data Quality Agent" in after["state"]["text"] and "none left blank" in after["state"]["text"]
          and after["state"]["warn"] is False and after["state"]["rows"] == 40, str(after["state"]))
    check("cleaning: a column with blanks still left keeps its warning",
          after["amount"]["warn"] is True and after["amount"]["rows"] == 20 and "5 left blank" in after["amount"]["text"],
          str(after["amount"]))
    ch = o["cleanHtml"]
    check("cleaning: the dropped column is named", ">notes<" in ch and "dropped: every value was empty" in ch)
    folded = ch[ch.find("<details"):] if "<details" in ch else ""
    check("cleaning: after 5 lines the rest is folded (warnings stay visible)",
          "SHOW" in folded and "MORE" in folded and ">d<" in folded and ">amount<" not in folded, folded[:300])
    check("cleaning: the null count uses the counts after the agent", ">5<" in ch)

    # after "Fill with Unknown"
    a = o["afterFill"]
    check("after Fill with Unknown: the column's line counts the fill and shows none left",
          a["text"] == '7 missing after this step · 7 filled by your choice (with "Unknown") · none left blank'
          and a["warn"] is False, str(a))
    check("after Fill with Unknown: the rendered report shows that line",
          "7 filled by your choice" in o["fillHtml"] and "7 left blank" not in o["fillHtml"])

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
