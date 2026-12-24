"""
test_cleaning_notice_view.py - the line about open points in the cleaning, rendered from the web app's real TypeScript.

  * amber with a status role when it touches the figure, grey when it does not, and nothing at all when nothing is open
  * the points are named in a closed list, and text from a file is shown as text
  * every page that shows a figure has the line: the components are read for it

Run from the "AST 2.0" folder:   python -m tests.frontend.test_cleaning_notice_view
"""
import os
import re

from tests.support import views

FAIL = []
# where a figure is shown: the component, and what it hands to the line
SHOWN = {"ResultDisplay": 1, "JoinResult": 1, "AutoAnalyzeReport": 1, "CsvAnalysisTab": 1, "SavedItem": 1, "Alerts": 1, "DashboardTile": 1, "MetricPage": 1, "MetricsHome": 1, "MonitorHome": 1, "WhyPanel": 1, "Investigate": 1, "BriefPage": 1}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


SCRIPT = r"""
const N = load("components/CleaningNotice").default;
const one = (o) => ({ name: "orders.csv", version: 1, recipe: null, open: 2, touching: 1, columns: ["amount"], points: [{ rule: "placeholder_number", column: "amount", count: 1200, text: "may stand for <b>missing</b>" }], failed: [], notCleaned: "", stopped: false, who: "", strong: true, text: "2 points are open in the cleaning. 1 touches `amount`, which is used here.", ...o });
process.stdout.write(JSON.stringify({
  strong: out(h(N, { found: [one({})] })), grey: out(h(N, { found: [one({ strong: false, touching: 0, text: "2 points are open." })] })),
  none: out(h(N, { found: [] })), missing: out(h(N, {})), old: out(h(N, { found: null })), two: out(h(N, { found: [one({}), one({ name: "people.csv" })] })),
  since: out(h(N, { found: [], since: "Since then 1 open point was settled." })),
}));
"""


def main():
    seen = views.render(SCRIPT)
    strong, grey = seen["strong"], seen["grey"]
    check("the strong line has the status role, the mark and the table's name", 'role="status"' in strong and "⚠" in strong and "orders.csv: 2 points are open" in views.words(strong), strong)
    check("the grey one has neither", "role=" not in grey and "⚠" not in grey and "text-muted" in grey, grey)
    check("nothing open, nothing shown, also for answers from before", seen["none"] == seen["missing"] == seen["old"] == "", seen["none"])
    check("one line for each table", "people.csv" in seen["two"] and seen["two"].count("<details>") == 2)
    check("the points are in a closed list, with their count", "<details>" in strong and "open=" not in strong and "1,200" in strong)
    check("text from the file stays text", "&lt;b&gt;missing" in strong and "<b>" not in strong)
    check("what became of the points of a saved answer", "Since then 1 open point was settled." in seen["since"])
    for name, least in SHOWN.items():
        with open(os.path.join(views.WEB, "components", name + ".tsx"), encoding="utf-8") as f:
            text = f.read()
        check(f"{name} shows it", len(re.findall(r"<CleaningNotice found=\{", text)) >= least)
    for name, needs in (("briefPdf.ts", "facts.cleaning"), ("pdfReport.ts", "openPoints")):
        with open(os.path.join(views.WEB, "lib", name), encoding="utf-8") as f:
            check(f"the PDF has it: {name}", needs in f.read())
    print()
    if FAIL:
        print(f"FAILED: {FAIL}")
        raise SystemExit(1)
    print("all checks passed")


if __name__ == "__main__":
    main()
