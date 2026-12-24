"""
clean_adapter_app.py - the way a file really takes in the app, for the scorer: the structure repair, pandas, and the rule cleaner with
the app's rule for "NA". `legacy` leaves out the first, and `stage0` uses a reader that the app does not use for questions.

    run(case_id, data, companions)      predictions for clean_score.py
    table(data, name)                   (cleaned table, its findings, the line of the file each row came from), also for clean_answers.py and clean_look.py
"""
from __future__ import annotations

from evaluation.clean_adapt import _pred, build_predictions, failure, norm_col, parse_raw, said_predictions
from evaluation.clean_adapter_legacy import CAPABILITIES, cell_text


def table(data: bytes, name: str = "data.csv"):
    from data_cleaning import findings
    from data_cleaning.cleaning import rule_based_clean
    from ingestion import file_reader
    raw = file_reader.read_tabular_file(data, name)
    out, log = rule_based_clean(raw, na_policy="safe")
    rows = [int(i) for i in out.attrs["source_rows"].values] if "source_rows" in out.attrs else list(range(len(out)))
    return raw, out, findings.of(out), rows, log


def run(case_id: str, data: bytes, companions: dict) -> dict:
    from data_cleaning import stage0_bridge
    try:
        raw, out, found, rows, log = table(data)
        _, _, info = stage0_bridge.repair(data)
    except Exception as e:  # noqa: BLE001 - a crash IS the result for this case
        return failure(case_id, f"{type(e).__name__}: {e}", CAPABILITIES)
    seen = parse_raw(data)
    lines = info["lines"] if info.get("changed") else [line for line, _ in seen["records"]]
    if len(lines) != len(raw):
        return failure(case_id, f"cannot align rows: the reader gave {len(raw)}, the file has {len(lines)}", CAPABILITIES)
    fields = dict([(seen["header_line"], seen["header"]), *seen["records"]])
    header_line = info.get("header_line") or seen["header_line"]
    file = {"header_line": header_line, "header": [h for h in fields.get(header_line, seen["header"])], "records": [(line, fields.get(line, [])) for line in lines],
            "blank_lines": info.get("blanks") or seen["blank_lines"]}
    file["header"] += [str(c) for c in raw.columns[len(file["header"]):]]
    names = [norm_col(c) for c in raw.columns]
    text = [[cell_text(v) for v in r] for r in out.itertuples(index=False, name=None)]
    doc = build_predictions(case_id, file, names, [str(c) for c in out.columns], text, [lines[r] for r in rows], log, CAPABILITIES)
    doc["predictions"] += [_pred(line, None, None, "quarantine", reason=reason) for line, reason in info.get("aside", [])]
    doc["predictions"] += said_predictions([f._replace(rows=tuple(lines[r] for r in f.rows if r < len(lines))) for f in found if f.rule != "structure"], file["header"])
    return doc
