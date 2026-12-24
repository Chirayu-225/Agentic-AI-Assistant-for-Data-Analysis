"""
test_history_views.py - what the History page, a reopened answer and the documents on My datasets show, rendered from the
real TypeScript.

Run from the "AST 2.0" folder:   python -m tests.frontend.test_history_views     (needs Node and the web app's packages)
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
const h = React.createElement, loaded = {};
const STUBS = { "next/navigation": { useRouter: () => ({}) }, "next/link": { __esModule: true, default: ({ children, ...p }) => h("a", p, children) },
  "next/dynamic": { __esModule: true, default: () => ({ data }) => h("div", { "data-plot": JSON.stringify(data) }) } };
function load(rel) {
  if (loaded[rel]) return loaded[rel].exports;
  const file = [rel, rel + ".tsx", rel + ".ts"].map((f) => path.join(web, f)).find((f) => fs.existsSync(f));
  const out = ts.transpileModule(fs.readFileSync(file, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const mod = (loaded[rel] = { exports: {} });
  new Function("require", "module", "exports", out)((n) => STUBS[n] ?? (n.startsWith("@/") ? load(n.slice(2)) : webRequire(n)), mod, mod.exports);
  return mod.exports;
}
const list = load("components/HistoryList"), item = load("components/SavedItem"), note = load("components/SaveNote").default, docs = load("components/DocumentList");
const row = (o) => ({ id: "1", type: "answer", kind: "question", title: "total revenue by region", status: "cross_checked", datasets: ["orders.csv"], versionNo: 2, savedAt: "2025-12-20T10:50:00+00:00", ...o });
const source = (o) => ({ id: "d", name: "orders.csv", url: "local://x", alias: "orders", versionNo: 2, currentVersionNo: 2, changed: false, ...o });
const out = (e) => renderToStaticMarkup(e);
const show = (i, response, sources = [source()], more = {}) => out(h(item.SavedAnswer, { data: { success: true, item: i, response, sources, ...more }, onAnalyze() {}, onAddToJoin() {} }));
const report = { success: true, filename: "orders.csv", insights: [{ finding: "North leads", action: "Look", verified: true }, { finding: "South follows", action: "Look", verified: false }],
  charts: [{ title: "Bars", why: "1", resultType: "chart", resultData: { data: [{ type: "bar", x: ["a"], y: [1] }], layout: {} } }, { title: "Lines", why: "2", resultType: "error", failed: true, spec: "s" }],
  followUps: [{ question: "Why north?", answer: "Because of C2." }] };
const rep = row({ type: "result", kind: "auto_analyze", status: "findings", findings: 2, verified: 1 });
const join = { success: true, reasoning: "r", code: "SELECT 1", summary: "Uses orders.", relationships: { links: [{ a: "orders", b: "people", on: ["id"], kind: "many-to-one" }], groups: [], allConnected: true, unlinked: [] },
  resultData: [{ country: "Peru", total: 5 }], rowCount: 1, resultId: "1", joinCheck: { tables: [{ table: "orders", rows: 3 }], resultRows: 1, showing: null, warnings: [], notes: [], columns: [], recount: { status: "matched", text: "Row count matched an independent recount." } } };
const joinRow = row({ type: "result", kind: "join", status: "beta", datasets: ["orders.csv", "people.csv"], versionNo: null });
const docRow = (o) => ({ id: "d1", name: "report.pdf", fileType: "pdf", status: "ready", passages: 249, personalData: "high", tables: 1, createdAt: "2025-12-20T10:50:00+00:00", indexedAt: "2025-12-20T10:51:00+00:00", ...o });
const docItem = row({ kind: "document_question", status: "beta", title: "What is the fee?", datasets: ["report.pdf"], versionNo: null });
const document = (o) => ({ id: "d1", name: "report.pdf", url: "local://x", indexedAt: "2025-12-20T10:51:00+00:00", currentIndexedAt: "2025-12-20T10:51:00+00:00", ready: true, changed: false, ...o });
const docAnswer = { success: true, answer: "The fee is 900 euros, and 45 euros when late [Passage 1].", sources: [{ passage: 1, text: "The fee is 900 euros a month.", distance: 0.1 }], figureCheck: { status: "missing", missing: ["45"] } };
process.stdout.write(JSON.stringify({
  docRows: out(h(docs.DocumentRows, { documents: [docRow(), docRow({ id: "d2", name: "notes.txt", status: "interrupted", passages: null, personalData: null }),
    docRow({ id: "d3", name: "plan.md", status: "failed", personalData: "none" }), docRow({ id: "d4", name: "memo.docx", status: "indexing", personalData: "medium" })], opening: null, onOpen() {} })),
  noDocs: out(h(docs.NoDocuments, { search: "" })), noDocsFound: out(h(docs.NoDocuments, { search: "x<i>" })),
  docAnswer: show(docItem, docAnswer, [], { document: document() }),
  docInsights: show(row({ kind: "document_insights", status: "beta", title: "Key insights" }), { success: true, insights: "- The fee is 900 euros [Passage 1].", sources: docAnswer.sources }, [], { document: document() }),
  docRow: out(h(list.HistoryRows, { items: [docItem] })),
  docLabel: item.savedLabel(docItem, [], document()),
  docSame: out(h(item.DocumentChanged, { document: document(), onAgain() {} })),
  docChanged: out(h(item.DocumentChanged, { document: document({ changed: true, currentIndexedAt: "2025-12-21T09:00:00+00:00" }), onAgain() {} })),
  docBroken: out(h(item.DocumentChanged, { document: document({ changed: true, ready: false }), onAgain() {} })),
  rows: out(h(list.HistoryRows, { items: [row(), row({ id: "2", status: "not_checked", title: "<b>x</b>" }), row({ id: "3", kind: "follow_up", status: "not_checked", title: "Why?" }), { ...rep, id: "4", title: "Auto-Analyze, 2 findings" }, { ...joinRow, id: "5", title: "countries" }, row({ id: "6", status: "not_answered" })] })),
  empty: ["all", "questions", "auto_analyze", "joins", "documents", "outside", "metrics"].map((tab) => out(h(list.NothingSaved, { tab, search: "" }))), none: out(h(list.NothingSaved, { tab: "all", search: "x<i>" })),
  page: out(h(list.default, { firstTab: "joins", firstSearch: "north" })),
  label: item.savedLabel(row(), [source()]), labels: item.savedLabel(joinRow, [source(), source({ name: "people.csv", versionNo: 1 })]),
  same: out(h(item.VersionChanged, { sources: [source()], again: "Ask again", onAgain() {} })),
  changed: out(h(item.VersionChanged, { sources: [source({ changed: true, currentVersionNo: 4 }), source({ id: "e", name: "people.csv" })], again: "Ask again on the current version", onAgain() {} })),
  question: show(row(), { success: true, resultType: "table", resultData: [{ region: "north", total: 90 }], code: "SELECT 1", method: "query_plan", basis: "Computed from a validated query plan, run as parameterised SQL and cross-checked by an independent second computation", rowsAnalyzed: 180 }),
  report: show(rep, report), closed: show(rep, report, [source({ changed: true, currentVersionNo: 3 })]), used: show(rep, report, [source()], { redosUsed: { 1: 2 } }),
  outside: show(row({ type: "result", kind: "outside_calculation" }), { success: true, resultType: "table", resultData: [{ region: "north", total: 90 }], code: "SELECT 1", method: "query_plan", basis: "Computed from a validated query plan", program: "Helper <i>", notes: ["Groups with fewer than 5 rows are shown together."] }),
  join: show(joinRow, join), noFile: show(joinRow, { ...join, resultId: null }), follow: show(row({ kind: "follow_up" }), { success: true, answer: "**Because** of C2.", reportId: "77" }),
  note: out(h(note, { saved: { note: "This answer could not be saved, so it will not be in your History." } })), fine: out(h(note, { saved: { id: "1", type: "answer" } })), old: out(h(note, {})),
}));
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail and not cond else ""))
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

    print("== the list ==")
    rows = [words(x) for x in re.findall(r"<li.*?</li>", o["rows"], re.S)]
    check("a row: time, title, dataset, status and Open", re.fullmatch(r"20 Dec, \d\d:\d\d total revenue by region orders\.csv ✓ cross-checked Open", rows[0]), rows[0])
    check("each status in words", [any(w in r for w in want) for r, want in zip(rows[1:], (["not cross-checked"], ["Follow-up: Why?"], ["1 of 2 verified"], ["BETA not cross-checked"], ["not answered"]))] == [True] * 5, rows)
    check("a join lists all its datasets", "orders.csv, people.csv" in rows[4], rows[4])
    check("a title is shown as text, never as page code", "&lt;b&gt;x&lt;/b&gt;" in o["rows"])
    check("Open leads to the right address, and says what it opens", 'href="/history/answer/1"' in o["rows"] and 'href="/history/result/4"' in o["rows"] and 'aria-label="Open countries"' in o["rows"])
    check("nothing there yet: what to do, for each tab", [words(x).split(".")[0] for x in o["empty"]] == ["Nothing is saved yet", "Nothing is saved yet", "You have no saved reports yet", "You have no saved join results yet", "You have no saved answers about documents yet", "There are no calculations by AI programs outside of this app yet", "No explanation of a metric is saved yet"], o["empty"])
    check("nothing found: says what was looked for", "No saved answer mentions “x&lt;i&gt;”." in o["none"])
    check("the seven tabs and a labelled search box, on the tab and search of the address", all(t in words(o["page"]) for t in ("All Questions Auto-Analyze Joins Documents Metrics AI programs", "SEARCH QUESTIONS AND DATASETS"))
          and re.search(r'aria-pressed="true"[^>]*>Joins<', o["page"]) and 'value="north"' in o["page"], words(o["page"]))

    print("\n== a saved answer ==")
    check("the label: when, and which version", o["label"] == "Saved 20 Dec 2025, version 2" and o["labels"] == "Saved 20 Dec 2025 · orders.csv version 2, people.csv version 1", (o["label"], o["labels"]))
    check("while the data is the same there is no notice", o["same"] == "")
    check("after a change: both versions in words, for the changed dataset only, and a way to ask again",
          words(o["changed"]) == "orders.csv has changed since: it is on version 4 now, and this was computed from version 2. Ask again on the current version", words(o["changed"]))
    check("a question: table, basis and code as before", all(x in words(o["question"]) for x in ("north 90", "cross-checked by an independent second computation", "180 rows", "How this was computed")), words(o["question"]))
    check("a calculation for an AI program: who asked, the figures and the notes", all(x in words(o["outside"]) for x in ("Asked by an AI program outside of this app: Helper &lt;i&gt;.", "north 90", "shown together")), words(o["outside"]))
    check("a report: one finding VERIFIED and the other not", o["report"].count("✓ VERIFIED") == 1 and all(x in o["report"] for x in ("North leads", "South follows")))
    check("... its drawn chart, the failed one with its button, and the follow-up", o["report"].count("data-plot") == 1 and "Redo analysis" in o["report"] and "Why north?" in o["report"] and "Because of C2." in words(o["report"]))
    check("... with its redos used up, no button", "Redo analysis" not in o["used"] and "Could not be drawn." in o["used"])
    check("... after a change of the data nothing new can be added to it", "Redo analysis" not in o["closed"] and "<input" not in o["closed"] and "Why north?" in o["closed"] and "<input" in o["report"])
    check("a join: BETA and not cross-checked, with the table, the SQL, the connections and the download",
          all(x in words(o["join"]) for x in ("BETA Answers from joined datasets are not cross-checked.", "HOW THE TABLES CONNECT", "orders ↔ people", "Peru 5", "Download CSV", "How this was computed", "WHAT THE QUERY DOES:")), words(o["join"]))
    check("... without a saved table there is no download", "Download" not in o["noFile"] and "Peru" in o["noFile"])
    check("only a question that was cross-checked says so", not [k for k in ("join", "noFile", "follow", "report", "docAnswer", "docInsights", "docRow") if re.search(r"(?<!not )cross-checked", words(o[k]))])
    check("a follow-up leads to its report", "Because of C2." in words(o["follow"]) and 'href="/history/result/77"' in o["follow"])

    print("\n== a saved answer about a document ==")
    check("its row: BETA, not cross-checked, with the document's name", "BETA not cross-checked" in words(o["docRow"]) and "report.pdf" in words(o["docRow"]), words(o["docRow"]))
    check("its label names the document", o["docLabel"] == "Saved 20 Dec 2025 · report.pdf", o["docLabel"])
    check("the answer: BETA, its passages to open and its figure check, as they were", all(x in words(o["docAnswer"]) for x in (
          "BETA Answers about documents are not cross-checked.", "The fee is 900 euros, and 45 euros when late", "The fee is 900 euros a month.", "45")), words(o["docAnswer"]))
    check("... the insights too", "The fee is 900 euros" in words(o["docInsights"]) and "BETA" in o["docInsights"])
    check("while the index is the same there is no notice", o["docSame"] == "")
    check("indexed again since: says so, and offers to ask again", words(o["docChanged"])
          == "report.pdf was indexed again since this answer, so its passages may be different now. Ask again on the current index", words(o["docChanged"]))
    check("not ready now: says so, and offers to open it", words(o["docBroken"])
          == "report.pdf cannot be asked about right now: its last indexing did not finish. Open it to index it again. Open the document", words(o["docBroken"]))

    print("\n== the documents on My datasets ==")
    docrows = [words(x) for x in re.findall(r"<li.*?</li>", o["docRows"], re.S)]
    check("a row: name, status, passages, personal data, date and Open", docrows[0] == "report.pdf ready 249 passages personal data: high 20 Dec 2025 Open", docrows[0])
    check("each state in words", [w in r for r, w in zip(docrows[1:], ("indexing was interrupted no passages yet personal data not checked",
          "indexing failed 249 passages no personal data found", "being indexed 249 passages personal data: medium"))] == [True] * 3, docrows)
    check("nothing there: what to do; nothing found: what was looked for", "Upload a PDF, Word or text file on the Documents tab" in words(o["noDocs"])
          and "No document has “x&lt;i&gt;” in its name." in o["noDocsFound"])

    print("\n== the note when saving did not work ==")
    check("one plain sentence, only when there is something to say", words(o["note"]) == "This answer could not be saved, so it will not be in your History." and o["fine"] == o["old"] == "")
    everything = " ".join(words(v) for k in o for v in (o[k] if isinstance(o[k], list) else [o[k]]))
    check("no Delete button where the page gave none, and no names from the code", not re.search(r"delete|cross_checked|not_checked|auto_analyze|follow_up|document_question|document_insights|uuid|null|undefined|NaN|\[object", everything, re.I), everything)
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
