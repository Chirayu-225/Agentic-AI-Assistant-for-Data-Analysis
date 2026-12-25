"""
test_dataset_views.py - what "My datasets" and an opened dataset show, rendered from the real TypeScript.

Run from the "AST 2.0" folder:   python -m tests.frontend.test_dataset_views     (needs Node and the web app's packages)
"""
import json
import os
import re
import shutil
import subprocess

FAIL = []
WEB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "AST NextJS"))
HARNESS = r"""
const fs = require("fs"), path = require("path"), { createRequire } = require("module");
const web = process.argv[2], webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript"), React = webRequire("react"), { renderToStaticMarkup } = webRequire("react-dom/server");
function load(rel) {
  const file = [rel, rel + ".tsx", rel + ".ts"].map((f) => path.join(web, f)).find((f) => fs.existsSync(f));
  const out = ts.transpileModule(fs.readFileSync(file, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const mod = { exports: {} };
  new Function("require", "module", "exports", out)((n) => n === "next/navigation" ? { useRouter: () => ({}) } : n.startsWith("@/") ? load(n.slice(2)) : webRequire(n), mod, mod.exports);
  return mod.exports;
}
const list = load("components/DatasetList"), notice = load("components/VersionNotice").default, h = React.createElement;
const row = (o) => ({ id: o.name, name: "a.csv", source: "upload", bytes: 2048, rows: 180, columns: 4, versions: 3, createdAt: "2025-12-01T10:00:00+00:00", changedAt: "2025-12-20T10:00:00+00:00", ...o });
const sources = ["upload", "drive", "mysql", "postgres", "document_table", "join"];
const out = (e) => renderToStaticMarkup(e);
const group = (o) => ({ documentId: "g1", documentName: "NorthPeak_FY2025_Corporate_Report.pdf", total: 6, open: false,
  tables: [1, 2, 3, 4, 5, 6].map((n) => row({ name: `NorthPeak_FY2025_Corporate_Report.pdf - Table ${n}, page ${n}.csv`, source: "document_table", versions: 1 })), ...o });
const groups = (gs, openGroups = {}) => out(h(list.DatasetGroups, { groups: gs, openGroups, onToggle() {}, opening: null, onOpen() {} }));
process.stdout.write(JSON.stringify({
  closed: groups([group({}), group({ documentId: "g2", documentName: "one.pdf", total: 1, tables: [row({ name: "one.pdf - Table 1, page 1.csv" })] })]),
  opened: groups([group({})], { g1: true }), searched: groups([group({ open: true, tables: group({}).tables.slice(2, 4) })]), pressed: groups([group({ open: true })], { g1: false }),
  rows: out(h(list.DatasetRows, { datasets: [row({ name: "orders.csv" }), row({ name: "<b>one</b>.csv", rows: 1, versions: 1, bytes: 12 }), row({ name: "new.xlsx", rows: null, versions: 1, bytes: 62914560 })], opening: null, onOpen() {} })),
  sources: sources.map((s) => out(h(list.DatasetRows, { datasets: [row({ source: s })], opening: null, onOpen() {} }))),
  busy: out(h(list.DatasetRows, { datasets: [row({ name: "orders.csv" })], opening: "orders.csv", onOpen() {} })),
  empty: out(h(list.NoDatasets, { search: "" })), nothing: out(h(list.NoDatasets, { search: "or<i>" })), page: out(h(list.default)),
  notice: out(h(notice, { filename: "orders.csv", facts: { versionNo: 3, changedBy: "Repeated rows removed", changedAt: "2025-12-20T10:00:00+00:00", agentRan: true } })),
}));
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:400]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    node = shutil.which("node")
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules", "react-dom")):
        print("SKIP - needs Node and the web app's node_modules (npm install)")
        return
    r = subprocess.run([node, "-", WEB], input=HARNESS, capture_output=True, text=True, encoding="utf-8", timeout=120)
    check("the views render under Node", r.returncode == 0, r.stderr[-1500:])
    if r.returncode:
        raise SystemExit(1)
    o = json.loads(r.stdout)
    words = lambda html: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()
    text = words(o["rows"])
    check("a row: name, source, size, rows, versions, date and Open", "orders.csv Upload · 2 KB 180 rows 3 versions 20 Dec 2025 Open" in text, text)
    check("one row and one version are not written as many", "12 bytes 1 row 1 version " in text, text)
    check("a file that was not read yet says so instead of a made-up number", "60.0 MB rows counted when opened" in text and "not counted" not in text, text)
    check("a name is shown as text, never as page code", "&lt;b&gt;one&lt;/b&gt;.csv" in o["rows"])
    check("every source in words", [s for s, html in zip(("Upload", "Google Drive", "MySQL", "PostgreSQL", "Table in a document", "Joined datasets"), o["sources"]) if s in words(html)]
          == ["Upload", "Google Drive", "MySQL", "PostgreSQL", "Table in a document", "Joined datasets"], o["sources"])
    print("\n== tables taken from documents ==")
    closed, opened = words(o["closed"]), words(o["opened"])
    check("closed: one line per document, how many tables, and a Show button, no table", "6 tables from NorthPeak_FY2025_Corporate_Report.pdf Show" in closed
          and "1 table from one.pdf Show" in closed and "Table 1, page 1" not in closed, closed)
    check("Show says what it shows", 'aria-label="Show 6 tables from NorthPeak_FY2025_Corporate_Report.pdf"' in o["closed"] and 'aria-expanded="false"' in o["closed"])
    check("open: every table with its name, and Hide", all(f"Table {n}, page {n}.csv" in opened for n in range(1, 7)) and "Hide" in opened and opened.count("Open") >= 6, opened)
    check("a table in a group is shown by its number and page: the document is named once, on top", opened.count("NorthPeak_FY2025_Corporate_Report.pdf") == 1
          and 'aria-label="Open NorthPeak_FY2025_Corporate_Report.pdf - Table 1, page 1.csv"' in o["opened"], opened)
    check("a search opens the group and shows the tables that matched, and says how many", "Table 3, page 3.csv" in words(o["searched"]) and "Table 1, page 1" not in words(o["searched"])
          and "2 of 6 tables match your search." in words(o["searched"]), words(o["searched"]))
    check("what the user pressed wins over the search", "Show" in words(o["pressed"]) and "Table 1, page 1" not in words(o["pressed"]))
    check("each button says what it opens", 'aria-label="Open orders.csv"' in o["rows"])
    check("while one opens, no other can be pressed", "Opening..." in o["busy"] and "disabled" in o["busy"])
    check("nothing there yet: what to do, in words", "You have no datasets yet. Upload a file" in words(o["empty"]))
    check("nothing found: says what was looked for", "No dataset has “or&lt;i&gt;” in its name." in o["nothing"], o["nothing"])
    check("the page has a labelled search box", "SEARCH BY NAME" in o["page"] and 'type="search"' in o["page"])
    everything = " ".join(words(v) for v in (o["rows"], *o["sources"], o["empty"], o["nothing"], o["page"], o["notice"], o["closed"], o["opened"], o["searched"]))
    check("no Delete button where the page gave none, and no names from the code", not re.search(r"delete|document_table|sha|uuid|null|undefined|parquet|_id", everything, re.I), everything)
    check("an opened dataset says which version it is and what made it", "orders.csv is open on version 3 Last change: Repeated rows removed, 20 Dec 2025." in words(o["notice"]), words(o["notice"]))
    print("\n== the field that takes a file ==")
    with open(os.path.join(WEB, "components", "FileUpload.tsx"), encoding="utf-8") as f:
        failed = f.read().split("} catch (err) {", 1)[1].split("} finally {", 1)[0]
    check("after a failed upload the field is empty, so the same file can be chosen again", 'inputRef.current.value = "";' in failed, failed)
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
