"""
clean_engine.py - one path for all cleaning: read, detect, propose, apply, check (section 4 of docs/design/cleaning-engine.md).

    clean(data, filename, answers) -> Cleaned       what follows from the file and the answers so far, applied and checked
    replay(data, filename, ops, sha256) -> Cleaned  the same for a list of operations that was kept with a version

Nothing here saves anything and nothing writes to the raw file. Only a Cleaned whose verdict is "verified" may become a version
(data_cleaning/clean_versions.py). ENGINE goes up when the rules find something else in the same file.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import NamedTuple, Optional

import pandas as pd

from data_cleaning import clean_apply, clean_check, clean_ops, clean_plan, findings, text_table
from data_cleaning.row_trace import SourceRows

ENGINE = 5


class Cleaned(NamedTuple):
    raw_sha256: str
    table: text_table.TextTable
    plan: clean_plan.Plan
    ops: list
    result: Optional[clean_apply.Result]
    verdict: clean_check.Verdict

    @property
    def plan_names(self) -> list:
        """The columns of the file, under the names they have in the result. Not those that the cleaning put beside them."""
        return next((o.params["names"] for o in self.ops if o.name == "name_columns"), None) or list(self.table.names)

    @property
    def digest(self) -> str:
        return clean_ops.digest(self.ops)

    def frame(self) -> pd.DataFrame:
        """The cleaned table for the rest of the app, with what was found in it and the raw row of each row."""
        if not self.verdict.ok:
            raise ValueError("only a checked table is used")
        out = self.result.frame()
        out.attrs["findings"] = findings.Findings(self.plan.as_findings())
        out.attrs["source_rows"] = SourceRows(self.result.rows)
        out.attrs["cleaning"] = json.dumps({"digest": self.digest, "raw": self.raw_sha256, "rows": len(self.table), "without": sorted(r for r, _ in self.result.aside)})
        return out


def read(data: bytes, filename: str, answers: dict | None = None, day=None) -> text_table.TextTable:
    """The text table, with the answers about the sheet and the line of the names. The questions stay on it, as answered ones."""
    told = lambda q, kind: v[len(kind) + 1:] if (v := (answers or {}).get(q, "")).startswith(kind + ":") else ""
    table = text_table.read(data, filename, sheet=told(clean_plan.SHEET, "sheet"))
    first = table.layout.params["header"]
    header = told(clean_plan.at(clean_plan.HEADER, table.sheet_place), "header")
    if header.isdigit() and any(str(c.get("line")) == header or header == "0" for a in table.asks if a["kind"] in clean_plan.HEADER_ASKS for c in a["candidates"]):
        layout = clean_ops.Op("use_layout", (), {**table.layout.params, "header": int(header)})
        table = replace(text_table.read(data, filename, layout), asks=table.asks, usual_sheet=table.usual_sheet)
    return replace(table, day=day, place=text_table.placed(table, first))


def clean(data: bytes, filename: str, answers: dict | None = None, known: clean_plan.Known = clean_plan.Known(), day=None) -> Cleaned:
    sha = hashlib.sha256(data).hexdigest()
    table = read(data, filename, answers, day)
    return with_plan(data, sha, table, clean_plan.plan(table, answers, known=known))


def with_plan(data: bytes, sha: str, table, found: clean_plan.Plan) -> Cleaned:
    """A step whose groundwork was switched off cannot run and goes too."""
    ops = list(found.ops)
    while True:
        try:
            return _done(data, sha, table, found._replace(ops=ops), ops, result=clean_apply.run(table, ops))
        except clean_apply.CannotRun as e:
            left = [o for o in ops if o.id != getattr(e, "op_id", "")]
            if len(left) == len(ops):
                return _done(data, sha, table, found, ops)
            ops = left


def replay(data: bytes, filename: str, ops: list, sha256: str, promised: dict | None = None) -> Cleaned:
    """Always from the raw file, and only from the one that the list was made for."""
    sha = hashlib.sha256(data).hexdigest()
    layout = next((o for o in ops if o.name == "use_layout"), None)
    table = text_table.read(data, filename, layout)
    if sha != sha256:
        return Cleaned(sha, table, clean_plan.Plan([], [], [], []), ops, None, clean_check.Verdict(clean_check.COULD_NOT, [("", "The stored file is not the one that this cleaning was made for.")]))
    return _done(data, sha, table, clean_plan.Plan(ops, [], [], []), ops, promised)


def _done(data: bytes, sha: str, table, found, ops: list, promised: dict | None = None, result=None) -> Cleaned:
    try:
        result = result or clean_apply.run(table, ops)
    except (clean_apply.CannotRun, clean_ops.Invalid) as e:
        return Cleaned(sha, table, found, ops, None, clean_check.Verdict(clean_check.COULD_NOT, [("", str(e))]))
    return Cleaned(sha, table, found, clean_ops.in_order(ops), result, clean_check.check(data, table, ops, result, promised))
