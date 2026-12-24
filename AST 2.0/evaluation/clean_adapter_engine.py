"""
clean_adapter_engine.py - the new pipeline (data_cleaning/clean_engine.py) for the scorer.

    run(case_id, data, companions)          predictions for clean_score.py, with automatic fixes only
    cleaned(data, name, answers)            for clean_look.py and clean_answers.py
"""
from __future__ import annotations

import datetime as dt

from evaluation.clean_adapt import _pred, build_predictions, failure, said_predictions

DAY = dt.date(2026, 12, 24)      # the upload day of every file, always the same: a score must not change with the calendar
CAPABILITIES = {"fix", "blank", "quarantine", "ignore", "keep", "ask", "flag"}


def cleaned(data: bytes, name: str = "data.csv", answers: dict | None = None):
    from data_cleaning import clean_engine
    out = clean_engine.clean(data, name, answers, day=DAY)
    if not out.verdict.ok:
        raise RuntimeError(f"the check stopped it: {out.verdict.problems[:2]}")
    return out


def run(case_id: str, data: bytes, companions: dict) -> dict:
    from data_cleaning.clean_apply import _texts
    try:
        done = cleaned(data)
    except Exception as e:  # noqa: BLE001 - a crash IS the result for this case
        return failure(case_id, f"{type(e).__name__}: {e}", CAPABILITIES)
    t, r = done.table, done.result
    line = [int(x) for x in t.lines]
    file = {"header_line": t.layout.params["header"], "header": list(t.names), "records": [(line[i], [c[i] for c in t.cells]) for i in range(len(t))], "blank_lines": t.blank}
    texts = []
    for c in r.columns.values():
        codes, words = _texts(c)
        texts.append([words[k] for k in codes.tolist()])
    names = next(o.params["names"] for o in done.ops if o.name == "name_columns")
    doc = build_predictions(case_id, file, names, list(r.columns), [list(row) for row in zip(*texts)], [line[i] for i in r.rows.tolist()], [], CAPABILITIES)
    doc["predictions"] = [p for p in doc["predictions"] if p["action"] != "dropped_unreported"]
    doc["predictions"] += [_pred(n, None, None, "quarantine", reason=reason) for n, reason, _ in t.aside] + [_pred(line[i], None, None, "quarantine", reason=reason) for i, reason in r.aside]
    doc["predictions"] += said_predictions([f._replace(rows=tuple(line[i] for i in f.rows)) for f in done.plan.as_findings()], t.names)
    return doc
