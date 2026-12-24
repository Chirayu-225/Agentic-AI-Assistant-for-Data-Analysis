"""
clean_review.py - what a person sees and decides about the cleaning of a file (section 7 of docs/design/cleaning-engine.md).

    page(space, dataset)                      the cards that wait, what was decided, and the automatic steps, each with its effect and examples
    apply(space, dataset, answers, agree)     one press of Apply: one version, or none. Raises Changed when a card is not the one that was on the screen
    start(space, dataset)                     the first version of a new file, with automatic steps only

The state of a cleaning is the raw file and the decisions about it. The operations follow from both, so nothing here is kept twice: an undo is a
decision too ("off" for an automatic step, "keep" for an answered question), and everything is done again from the raw file.

A card has a digest of exactly what it would do, down to every cell. A decision names it. If the card is another one by now, nothing is applied,
and the database refuses it as well (migration 0044). Examples are read from the raw file for the page and never kept.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import NamedTuple, Optional

import numpy as np

from data_cleaning import clean_apply, clean_engine, clean_ops, clean_plan, clean_recipe, clean_versions, text_table
from data_cleaning.clean_apply import Column
from storage import cleaning_decisions, cleaning_lists, local_store, versions

EXAMPLES = 5
MOST_ANSWERS = 300
NOT_YOURS = "Only the person who added this data decides about its cleaning. If that person is not there, an owner of the workspace can."
TOO_LARGE = "This file is over 50 MB, so it is not cleaned."


class Refused(RuntimeError):
    """str(e) is written for the user. Nothing was changed."""


class Changed(Refused):
    """What was on the screen is not what would be done now."""

    def __init__(self):
        super().__init__("The proposals changed since this page was opened. Nothing was applied. Look at them once more.")


class _State(NamedTuple):
    data: bytes
    sha: str
    look: clean_plan.Look
    answers: dict
    now: clean_engine.Cleaned
    known: clean_plan.Known

    @property
    def table(self):
        return self.look.table


def _state(space, dataset) -> _State:
    data = local_store.load(dataset.url, space)
    if data is None:
        raise Refused("The stored file of this dataset is missing or was changed outside the app. Upload it again.")
    if too_large(data, dataset.name):
        raise Refused(TOO_LARGE)
    answers = cleaning_decisions.decided(space, dataset.id)
    try:
        table = clean_engine.read(data, dataset.name, answers, dataset.created_at)
    except text_table.Unreadable as e:
        raise Refused(str(e)) from None
    look = clean_plan.Look(table, answers)
    known = clean_recipe.context(space, dataset) or clean_plan.Known()
    sha = hashlib.sha256(data).hexdigest()
    return _State(data, sha, look, answers, clean_engine.with_plan(data, sha, table, clean_plan.plan(table, answers, look, known=known)), known)


def too_large(data: bytes, filename: str) -> bool:
    from ingestion.file_reader import should_use_large_csv_path
    return should_use_large_csv_path(data, filename)


# ── what a choice would do ───────────────────────────────────────────────────

def _column(s: _State, name: str, ops: list) -> clean_apply.Result:
    """One column with the operations that change it, and the columns that these read. Its rows are all rows of the file."""
    ours = [o for o in ops if name in o.columns]
    others = {c for o in ours for c in o.uses} - {name}
    ours += [o for o in ops if len(o.columns) == 1 and o.columns[0] in others and not o.uses - set(o.columns)]
    return clean_apply.run_columns({n: s.table.cells[s.look.names.index(n)] for n in (name, *sorted(others))}, ours)


def _hash(column: Column) -> str:
    codes, texts = clean_apply._texts(column)
    order = {t: i for i, t in enumerate(sorted(set(texts)))}
    number = np.array([order[t] for t in texts] or [0], dtype="<i8")[codes]
    return hashlib.sha256(json.dumps([column.kind, sorted(order)], ensure_ascii=False).encode() + number.tobytes()).hexdigest()


def _text(column: Column, i: int) -> str:
    v = column.values[i]
    return clean_ops.cell_text(v.astype("datetime64[us]").item() if isinstance(v, np.datetime64) else v)


def _preview(s: _State, q: clean_plan.Question, key: str) -> dict:
    """What this choice does to the column, against the table as it is now."""
    name = q.column or _exchanged(s, q)[0]
    ops = clean_plan.plan(s.table, {**s.answers, q.id: key}, s.look, None if q.rule in _ACROSS else name, s.known).ops
    after, before = _column(s, name, ops), _column(s, name, s.now.ops)
    new, old, raw = after.columns[name], before.columns[name], s.table.cells[s.look.names.index(name)]
    (nc, nt), (oc, ot) = clean_apply._texts(new), clean_apply._texts(old)
    a, b = np.array(nt or [""], dtype=object)[nc], np.array(ot or [""], dtype=object)[oc]
    other = a != b
    rows = q.rows or np.flatnonzero(other | (new.kind != old.kind)).tolist()
    seen, examples = set(), []
    for i in rows:
        if raw[i] not in seen and raw[i].strip():
            seen.add(raw[i])
            examples.append({"line": int(s.table.lines[i]), "before": raw[i][:200], "after": str(a[i])[:200]})
            if len(examples) == EXAMPLES:
                break
    out = {"kind": new.kind, "cells": int(other.sum()), "blank": int(((a == "") & (raw != "")).sum()), "examples": examples, "after": _hash(new)}
    if more := [c for c in after.columns if c not in s.look.names]:
        out["more"] = more
    if out["blank"] and name not in after.sides:
        out["beside"] = False                           # the text is not in the table any more, only in the uploaded file
    if new.kind == "number":
        out["sum"] = [clean_ops.total(v for v in old.values.tolist() if v == v) if old.kind == "number" else "", clean_ops.total(v for v in new.values.tolist() if v == v)]
    return out


def _offered(s: _State, q: clean_plan.Question, key: str) -> list:
    """The operations of a choice of the checks of values."""
    return next((ops for a in s.look.first or () if (a.rule, a.column, a.detail) == (q.rule, q.column, q.detail) for k, _, ops in a.choices if k == key), [])


def _exchanged(s: _State, q: clean_plan.Question) -> tuple:
    return next((o.columns for c in q.choices for o in _offered(s, q, c.key) if o.name == "swap_columns"), ())


def _of_rows(s: _State, q: clean_plan.Question, key: str) -> dict:
    """Rows that go: how many, and what that does to the sums."""
    if key == clean_plan.KEEP:
        return {"rows": 0}
    here = {int(r): i for i, r in enumerate(s.now.result.rows)}
    which = {r for o in _offered(s, q, key) if o.name == "set_aside_rows" for c in o.params["where"] for r in c["value"]} or set(q.rows)          # the first ones or the later ones
    at = [here[r] for r in sorted(which) if r in here]
    sums = []
    for name, c in s.now.result.columns.items():
        if c.kind == "number" and at:
            values = c.values
            gone = values[at]
            if np.nansum(np.abs(gone)):
                rest = np.delete(values, at)
                sums.append({"column": name, "before": clean_ops.total(v for v in values.tolist() if v == v), "after": clean_ops.total(v for v in rest.tolist() if v == v)})
    examples = [{"line": int(s.table.lines[r]), "before": " | ".join(c[r] for c in s.table.cells)[:300], "after": ""} for r in sorted(which)[:EXAMPLES]]
    return {"rows": len(which) if _offered(s, q, key) else q.count, "sums": sums[:5], "examples": examples}


_ACROSS = ("swapped", "fill_by_rule")       # what is worked out from more than one column
_FILE = ("sheet", "structure", "renamed")


def _card(s: _State, q: clean_plan.Question) -> dict:
    chosen = s.answers.get(q.id, "")
    choices = []
    for c in q.choices:
        rows_go = not (q.column or _exchanged(s, q)) or q.rule == "renamed" or any(o.name == "set_aside_rows" for o in _offered(s, q, c.key))
        does = {} if q.rule in _FILE and not q.rows else _of_rows(s, q, c.key) if rows_go else _preview(s, q, c.key)
        choices.append({"key": c.key, "words": c.words, "chosen": c.key == chosen, **does})
    said = [s.sha, clean_engine.ENGINE, q.rule, q.column, q.words, q.count, list(map(int, q.rows)), [{k: v for k, v in c.items() if k != "chosen"} for c in choices]]
    return {"question": q.id, "rule": q.rule, "column": q.column, "words": q.words, "count": q.count, "choices": [{k: v for k, v in c.items() if k != "after"} for c in choices],
            "chosen": chosen, "seen": hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest(), "_after": {c["key"]: c.get("after") for c in choices}}


def _step(s: _State, op: clean_ops.Op, on: bool, effect: Optional[clean_ops.Effect]) -> dict:
    e = effect or clean_ops.Effect()
    said = [s.sha, clean_engine.ENGINE, op.to_dict(), on, e.to_dict()]
    fixed = op.name in ("use_layout", "name_columns")
    return {"question": clean_plan.step_of(op), "rule": op.name, "column": op.columns[0] if op.columns else "", "words": clean_ops.sentence(op), "count": e.changed + e.aside, "blank": e.blanks, "unread": e.unread,
            "on": on, "fixed": fixed, "seen": hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest()}


def _cards(s: _State) -> tuple:
    """-> (cards that wait, cards that were answered, automatic steps)"""
    found = s.now.plan
    waits, done = [_card(s, q) for q in found.questions], [_card(s, q) for q in found.answered]
    all_ops = clean_plan.plan(s.table, {k: v for k, v in s.answers.items() if not k.startswith("step:")}, s.look, known=s.known).ops
    running = {o.id for o in s.now.ops}
    by_answer = set()
    for q in found.answered:                    # an operation that is there only because of an answer is taken back with the answer
        without = {o.id for o in clean_plan.plan(s.table, {**s.answers, q.id: clean_plan.KEEP}, s.look, (q.column or None) if q.rule != "renamed" else None, s.known).ops}
        mine = {o.id for o in s.now.ops if (o.columns[:1] == (q.column,) if q.column else not o.columns)}
        by_answer |= mine - without | {o.id for o in _offered(s, q, s.answers.get(q.id, ""))}
    steps = [_step(s, o, o.id in running, s.now.result.effects.get(o.id) if s.now.result else None) for o in all_ops if o.id not in by_answer]
    return waits, done, steps


def _weight(card: dict) -> tuple:
    return (card["rule"] not in _FILE, -max([c.get("rows", 0) + c.get("cells", 0) for c in card["choices"]] + [card["count"]]), card["question"])


def _grouped(cards: list) -> list:
    """Equal fixes form one card: the same rule with the same choices. Each column in it keeps its own tick."""
    groups = defaultdict(list)
    for c in sorted(cards, key=_weight):
        groups[c["rule"], tuple((x["key"], x["words"]) for x in c["choices"])].append(c)
    return [{"rule": rule, "items": items, "count": sum(i["count"] for i in items)} for (rule, _), items in groups.items()]


def _steps_grouped(steps: list) -> list:
    groups = defaultdict(list)
    for x in steps:
        groups[x["rule"], x["on"]].append(x)
    return [{"rule": rule, "on": on, "items": items, "count": sum(i["count"] for i in items)} for (rule, on), items in groups.items()]


# ── the page ─────────────────────────────────────────────────────────────────

def _is_new(version) -> bool:
    return version is not None and version.kind == clean_versions.KIND


def _compared(space, dataset, s: _State) -> dict:
    """For a dataset that the cleaning from before made: what becomes other when the new one takes over."""
    old, new = present(space, dataset, s.data), s.now.result
    out = []
    for name in dict.fromkeys([*map(str, old.columns), *new.columns]):
        if name not in old.columns or name not in new.columns:
            out.append({"column": name, "words": "is only in the new table" if name in new.columns else "is not in the new table"})
            continue
        was, now = old[name], new.columns[name]
        number = was.dtype.kind in "iuf"
        if number != (now.kind == "number"):
            out.append({"column": name, "words": "stays text until a question is answered" if number else "is read as numbers now"})
        elif (was.dtype.kind == "M") != (now.kind == "date"):
            out.append({"column": name, "words": "stays text until a question is answered" if was.dtype.kind == "M" else "is read as dates now"})
        elif number:
            a, b = clean_ops.total(v for v in was.tolist() if v == v), clean_ops.total(v for v in now.values.tolist() if v == v)
            if a != b:
                out.append({"column": name, "words": f"adds up to {b}, before to {a}"})
    return {"rows": [len(old), len(new.rows)], "columns": out[:200], "count": len(out) + (len(old) != len(new.rows))}


def present(space, dataset, data: bytes):
    """The table that the app uses for this dataset now."""
    if dataset.version is not None and not dataset.version.is_original:
        return versions.load(space, dataset.version)
    from data_cleaning.cleaning import rule_based_clean
    from ingestion.file_reader import read_tabular_file
    from storage import cache_layer
    return cache_layer.cached_rule_clean(read_tabular_file(data, dataset.name), data, rule_based_clean)[0]


def page(space, dataset) -> dict:
    """str keys only, ready for the browser. Examples hold values of the file: they go to members of the workspace and nowhere else."""
    s = _state(space, dataset)
    waits, done, steps = _cards(s)
    rows = [cleaning_decisions.Shown(c["question"], c["rule"], c["column"], c["count"], c["seen"], c in waits) for c in [*waits, *done, *(x for x in steps if not x["fixed"])]]
    cleaning_decisions.shown(space, dataset.id, rows, clean_engine.ENGINE)
    right = cleaning_decisions.right(None, space, dataset.id)
    hidden = lambda cards: [{k: v for k, v in c.items() if not k.startswith("_")} for c in cards]
    out = {"right": right, "new": _is_new(dataset.version), "stopped": "" if s.now.verdict.ok else " ".join(w for _, w in s.now.verdict.problems[:3]),
           "waiting": _grouped(hidden(waits)), "answered": hidden(done), "steps": _steps_grouped(steps),
           "versions": _versions(space, dataset),
           "said": [{"rule": f.rule, "column": f.column, "count": f.count, "words": f.words, "failed": f.result == "failed"} for f in s.now.plan.findings]}
    if not out["new"] and s.now.verdict.ok:
        out["compared"] = _compared(space, dataset, s)
    return out


def apply(space, dataset, answers: list, agree: bool = False) -> dict:
    """answers: [{"question", "choice", "seen"}]. -> {"applied", "version", "waiting"}"""
    right = cleaning_decisions.right(None, space, dataset.id)
    if not right:
        raise Refused(NOT_YOURS)
    if len(answers) > MOST_ANSWERS or len({a["question"] for a in answers}) != len(answers):
        raise Refused("That is not a set of answers.")
    if not answers and _is_new(dataset.version):
        raise Refused("Nothing was chosen.")
    if not _is_new(dataset.version) and not agree:
        raise Refused("The cleaning rules are new, and some figures change. Agree to that first.")
    s = _state(space, dataset)
    waits, done, steps = _cards(s)
    there = {c["question"]: c for c in [*waits, *done, *(x for x in steps if not x["fixed"])]}
    for a in answers:
        card = there.get(a["question"])
        if card is None or card["seen"] != a["seen"]:
            raise Changed()
        if a["choice"] not in ({c["key"] for c in card["choices"]} if "choices" in card else {clean_plan.OFF, clean_plan.ON}):
            raise Refused("That choice is not offered.")
    given = {**s.answers, **{a["question"]: a["choice"] for a in answers}}
    cleaned = clean_engine.clean(s.data, dataset.name, given, s.known, dataset.created_at)
    kept = lambda conn: cleaning_decisions.decide(conn, space, dataset.id, [(a["question"], a["choice"], a["seen"]) for a in answers], right)
    before = dataset.version.id if dataset.version is not None and not dataset.version.is_original else None
    try:
        _as_shown(cleaned, answers, there)
        version = clean_versions.save(space, dataset, cleaned, decided=True, answers=given, also=kept, instead_of=before)
    except versions.Refused:
        raise Changed() from None
    except clean_versions.NotSaved:
        cleaning_decisions.stop(space, dataset.id, before, clean_engine.ENGINE)           # so that every figure says it
        raise
    return {"applied": len(answers), "version": str(version), "waiting": len(cleaned.plan.questions)}


def back(space, dataset, number: int, instead: int) -> None:
    """To an earlier version, or to the file as it came (1). `instead`: the number of the version that was in use when the page was opened."""
    right = cleaning_decisions.right(None, space, dataset.id)
    if not right:
        raise Refused(NOT_YOURS)
    there = {v.number: v for v in versions.history(space, dataset.id)}
    if number not in there or instead not in there:
        raise Refused("That version is not there.")
    try:
        made = cleaning_lists.get(space, dataset.id, there[number].id) if there[number].kind == clean_versions.KIND else None
        versions.use(space, dataset.id, there[number].id, there[instead].id, also=lambda conn: made is not None and cleaning_decisions.restore(conn, space, dataset.id, made.answers, right))
    except (versions.Refused, versions.Gone):
        raise Changed() from None


def _versions(space, dataset) -> list:
    return [{"number": v.number, "words": v.words, "at": v.created_at.isoformat(timespec="seconds"), "now": dataset.version is not None and v.id == dataset.version.id} for v in versions.history(space, dataset.id)]


def _as_shown(cleaned, answers: list, there: dict) -> None:
    """The column that comes out is the one that the card promised. Only for a column with one answer: two answers together were not on one card."""
    by_column = defaultdict(list)
    for a in answers:
        by_column[there[a["question"]]["column"]].append(a)
    for name, given in by_column.items():
        want = there[given[0]["question"]].get("_after", {}).get(given[0]["choice"])
        if not name or len(given) > 1 or want is None or cleaned.result is None or len(cleaned.result.aside):
            continue
        if _hash(cleaned.result.columns[name]) != want:
            raise clean_versions.NotSaved(f"Cleaning was stopped and nothing was changed. `{name}` would not become what was shown.")


def start(space, dataset) -> bool:
    """Automatic steps on a file that nobody cleaned yet. False when it was not possible: then the file is used as before, and that is said beside figures."""
    if dataset.version is not None and not dataset.version.is_original:
        return False
    try:
        s = _state(space, dataset)
        clean_versions.save(space, dataset, s.now, decided=False, instead_of=None)
    except (Refused, clean_versions.NotSaved, versions.Refused, versions.Gone) as e:
        print(f"[cleaning] a new file keeps the cleaning from before: {type(e).__name__}", flush=True)
        return False
    return True
