"""
test_notices.py - every place that opens a table for a person says what is open in its cleaning (section 13 of docs/design/cleaning-engine.md).

It reads the code: each function that calls one of the OPENERS has to be in the list below, with where the notice is said or why there is
nothing to say. A new function that opens a table fails here until somebody has thought about it. The places that show a figure are named
too, and their code has to ask for the notice.

Run from the "AST 2.0" folder:   python -m tests.architecture.test_notices
"""
import ast
import os
import sys

from tests.architecture.test_package_boundaries import ROOT, modules

OPENERS = {"read_table", "table_or_sample", "cached_rule_clean", "read_tabular_file", "with_table", "table", "load", "read", "get"}
ONLY_OF = {"load": {"versions"}, "read": {"source"}, "get": {"working_table"}, "table": {"this", "self"}, "read_table": {"versions", "", "pq"}}       # these names mean many things: only as a part of these

RAW = "below the places that show something: it hands the table on"
NO_FIGURE = "gives no figure of the data: "
ASKS = "asks the AI or prepares that; the answer is given by a place below that says it"
CLEANING = "a part of cleaning, or of its report"
SAID = {
    "analysis/analysis_service.py": ASKS, "analysis/auto_analyze_service.py": ASKS, "analysis/multi_table_service.py": ASKS,
    "analysis/profile_service.py": "the page shows it above the profile, see api.py:profile",
    "api.py:_count_rows": NO_FIGURE + "rows and columns of a new file", "api.py:_names": NO_FIGURE + "names of columns, for the notice itself",
    "api.py:_data_checks_payload": CLEANING, "api.py:_data_checks_response": CLEANING, "api.py:open_dataset": NO_FIGURE + "the address", "api.py:clean": CLEANING,
    "api.py:auto_analyze_chart": "a chart of a report, which says it",
    "data_cleaning/": CLEANING, "ingestion/": RAW, "storage/": RAW, "jobs/dataset.py": RAW, "metrics/source.py": RAW,
    "jobs/privacy.py": NO_FIGURE + "what is sent to the AI", "metrics/catalogue.py": "the values go to bi_routes.py, which says it", "monitoring/arrivals.py": NO_FIGURE + "whether a file fits",
    "monitoring/sheet.py": NO_FIGURE + "the last day of a file", "outside/files.py": RAW, "evaluation/": "measures the others", "analysis/join_present.py": "a column of a result, not a dataset", "execution/": "the sandbox gets a table that was opened elsewhere", "jobs/investigation_job.py:ask": ASKS,
}
# The functions that show a figure, and what each has to contain.
SHOW = {
    "api.py:analyze": "this.cleaning(", "api.py:profile": "this.cleaning(", "api.py:auto_analyze": "_with_cleaning(", "api.py:auto_analyze_followup": "_with_cleaning(",
    "api.py:multi_table_query": "this.cleaning(", "api.py:_opened_item": "_cleaning_since(", "jobs/dataset_jobs.py:report": "this.cleaning(", "jobs/investigation_job.py:run": "notices.of_feed(",
    "outside/files.py:describe": "open_points.of_table(", "outside/files.py:list_data": "open_points.of_list(", "outside/calculate.py:calculate": "open_points.of_table(", "outside/answers.py:get_answer": "open_points.of_answer(",
    "monitoring/why.py:where": "notices.of_feed(", "briefs/facts.py:gather": "notices.of_feed(", "bi_routes.py:list_metrics": "notices.of_feed(", "bi_routes.py:one_metric": "notices.of_feed(",
    "bi_routes.py:preview_metric": "notices.of_feed(", "bi_routes.py:one_kpi": "notices.of_feed(", "bi_routes.py:list_kpis": "notices.of_feed(", "bi_routes.py:_tile": "notices.of_feed(",
    "bi_routes.py:list_alerts": "_open_points(", "bi_routes.py:alert_now": "_open_points(",
}
FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def _called(node: ast.Call):
    """(the name before the dot, the name), such as ("versions", "load")."""
    f = node.func
    if isinstance(f, ast.Name):
        return "", f.id
    if isinstance(f, ast.Attribute):
        inner = f.value
        return (inner.id if isinstance(inner, ast.Name) else inner.attr if isinstance(inner, ast.Attribute) else inner.value.id if isinstance(inner, ast.Subscript) and isinstance(inner.value, ast.Name) else "?"), f.attr
    return "?", ""


def opens(text: str) -> dict:
    """{name of the function (the outermost that is no route container): the openers it calls}"""
    out = {}

    def visit(node, name):
        for child in ast.iter_child_nodes(node):
            inside = name
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and name in ("", "add"):
                inside = child.name
            if isinstance(child, ast.Call):
                before, called = _called(child)
                if called in OPENERS and (called not in ONLY_OF or before in ONLY_OF[called]):
                    out.setdefault(name, set()).add(f"{before}.{called}" if before else called)
            visit(child, inside)
    visit(ast.parse(text), "")
    return out


def bodies(text: str) -> dict:
    lines, tree = text.splitlines(), ast.parse(text)
    return {n.name: "\n".join(lines[n.lineno - 1:n.end_lineno]) for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def unsaid(path: str, text: str) -> list:
    """The functions of a module that open a table and are in neither list."""
    path = path.replace(os.sep, "/")
    return [f"{path}:{name}" for name in opens(text) if f"{path}:{name}" not in SAID and f"{path}:{name}" not in SHOW and not any(path == k or (k.endswith("/") and path.startswith(k)) for k in SAID)]


def main():
    texts = {}
    for _, path in modules():
        with open(os.path.join(ROOT, path), encoding="utf-8") as fh:
            texts[path.replace(os.sep, "/")] = fh.read()
    missing = [m for path, text in texts.items() for m in unsaid(path, text)]
    check("every function that opens a table is known here", not missing, missing)
    for place, needs in SHOW.items():
        path, name = place.split(":")
        check(f"{place} asks what is open", needs in bodies(texts[path]).get(name, ""))
    check("the list names no place that is gone", all((k.split(":")[0] in texts or any(p.startswith(k) for p in texts)) and (":" not in k or k.split(":")[1] in bodies(texts[k.split(":")[0]])) for k in [*SAID, *SHOW]))
    new = "from metrics import source\ndef fresh_page(space, d):\n    return source.read(space, d)['amount'].sum()\n"
    check("a new page that opens a table without it is found", unsaid("reports/page.py", new) == ["reports/page.py:fresh_page"])
    check("... also with a kept version", unsaid("bi_routes.py", "def add(app):\n    def total(space, v):\n        return versions.load(space, v)\n") == ["bi_routes.py:total"])
    print()
    if FAIL:
        print(f"FAILED: {FAIL}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
