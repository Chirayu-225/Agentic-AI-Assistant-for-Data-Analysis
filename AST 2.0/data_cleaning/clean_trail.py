"""
clean_trail.py - the audit trail of a version that the new cleaning made (section 17 of docs/design/cleaning-engine.md).

    build(data, filename, sha256, ops) -> (ledger, summary)

The entries come from the operations: the list is done again from the raw file, and after each operation the cells it changed and the rows it set aside
are written down. So each change names the sentence a person saw, and a column that became numbers or dates has an entry for each cell whose text is
not just written another way. At the end the raw text is compared with the result: a cell that differs and that no operation explains is reported.
"""
from __future__ import annotations

import numpy as np

from audit import audit_ledger as al
from data_cleaning import clean_apply, clean_engine, clean_ops, text_table

STAGE = "Cleaning"


class Trail(al.Ledger):
    """Counts are exact; the entries stop at audit_ledger.MAX_STORED, which the page says."""

    def __init__(self, table, names: list):
        super().__init__(clean_apply.run_columns(dict(zip(names, table.cells)), []).frame())
        self.lines, self.cells_of = np.asarray(table.lines, dtype=np.int64), dict(zip(names, table.cells))
        self.touched = {}                       # {column: the raw rows that an operation changed}
        self.gone = set()
        self.stages.append(STAGE)
        self.key_name = names[0] if names else ""

    def many(self, op, action: str, rows: np.ndarray, column, before: list, after: list) -> None:
        rule = clean_ops.sentence(op)
        self.counts[(STAGE, rule, action, column)] += len(rows)
        self.rows_touched.update(rows.tolist())
        room = al.MAX_STORED - len(self.entries)
        self.truncated |= len(rows) > room
        for r, b, a in zip(rows[:max(room, 0)].tolist(), before, after):
            self.entries.append({"stage": STAGE, "rule": rule, "action": action, "row": int(self.lines[r]), "key": al._short(self.cells_of[self.key_name][r], 40) if self.key_name else "",
                                 "column": column, "before": al._short(b), "after": al._short(a)})

    def watch(self, op, columns: dict, rows: np.ndarray, state) -> None:
        if len(state.rows) != len(rows):
            out = np.setdiff1d(rows, state.rows)
            self.gone.update(out.tolist())
            self.many(op, "removed", out, None, [" | ".join(str(c[r]) for c in self.cells_of.values()) for r in out[:al.MAX_STORED].tolist()], [""] * len(out))
            return
        for name, new in state.columns.items():
            old = columns.get(name)
            if old is new:
                continue
            if old is None:
                self.columns_added.append({"stage": STAGE, "column": name})
                continue
            before, after = written(old), written(new)
            other = before != after
            self.touched[name] = self.touched.get(name, np.zeros(len(self.lines), dtype=bool))
            self.touched[name][rows[other]] = True
            if old.kind != new.kind:
                self.conversions.append({"stage": STAGE, "column": name, "count": int((after != "").sum()), "to": {"date": "dates", "number": "numbers"}.get(new.kind, new.kind)})
            for action, which in (("blanked", other & (after == "")), ("filled", other & (before == "")), ("changed", other & (before != "") & (after != ""))):
                if which.any():
                    self.many(op, action, rows[which], name, before[which][:al.MAX_STORED].tolist(), after[which][:al.MAX_STORED].tolist())

    def reconcile(self, final) -> dict:
        """Every cell of the raw text against the result, whatever the size."""
        bad, count, here = [], 0, final.rows
        missing = np.setdiff1d(np.arange(len(self.lines)), np.append(here, np.fromiter(self.gone, dtype=np.int64, count=len(self.gone))))
        count += len(missing)
        bad += [{"row": int(self.lines[r]), "column": None, "before": "(whole row)", "after": "missing from the final table"} for r in missing[:10]]
        for name, texts in self.cells_of.items():
            if name not in final.columns:
                continue
            now, raw = written(final.columns[name]), np.asarray(texts, dtype=object)[here]
            explained = self.touched.get(name)
            other = (now != raw) & (True if explained is None else ~explained[here])
            count += int(other.sum())
            bad += [{"row": int(self.lines[here[i]]), "column": name, "before": al._short(raw[i]), "after": al._short(now[i])} for i in np.flatnonzero(other)[:10]]
        return {"count": count, "examples": bad[:10], "checked": True, "reason": ""}


def written(column) -> np.ndarray:
    codes, texts = clean_apply._texts(column)
    return np.array(texts or [""], dtype=object)[codes] if len(codes) else np.array([], dtype=object)


class _Final:
    """What Ledger.summary asks of the final table."""

    def __init__(self, result):
        self.rows, self.columns = result.rows, result.columns

    def __len__(self):
        return len(self.rows)


def build(data: bytes, filename: str, sha256: str, ops: list) -> tuple:
    table = text_table.read(data, filename, next((o for o in ops if o.name == "use_layout"), None))
    names = next((o.params["names"] for o in ops if o.name == "name_columns"), None) or table.names
    trail = Trail(table, names)
    result = clean_apply.run(table, ops, trail.watch)
    promised = clean_engine.replay(data, filename, ops, sha256)
    for a in table.aside[:200]:
        trail.notes.append(f"Line {int(a[0])} is not a row of the table and was set aside.")
    trail.duplicate_groups = lambda _final, columns=None: {"groups": 0, "rows": 0, "extra": 0, "sample": []}       # copies are a card now
    summary = trail.summary(_Final(result))
    summary["verified"] = promised.verdict.ok
    return trail, summary
