"""
clean_review.py - what a person sees and decides about the cleaning of a file (section 7 of docs/design/cleaning-engine.md).

    page(space, dataset)                      the cards that wait, what was decided, and the automatic steps, each with its effect and examples
    apply(space, dataset, answers, agree)     one press of Apply: one version, or none. Raises Changed when a card is not the one that was on the screen
    ask_ai(space, dataset, call)              one call for a layout that is new and has open questions (clean_ai.py)
    start(space, dataset)                     the first version of a new file, with automatic steps only

The state of a cleaning is the raw file and the decisions about it. The operations follow from both, so nothing here is kept twice: an undo is a
decision too ("off" for an automatic step, "keep" for an answered question), and everything is done again from the raw file.

A card has a digest of exactly what it would do, down to every cell. A decision names it. If the card is another one by now, nothing is applied,
and the database refuses it as well (migration 0044). Examples are read from the raw file for the page and never kept.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from collections import defaultdict
from typing import NamedTuple, Optional

import numpy as np

from data_cleaning import clean_ai, clean_apply, clean_engine, clean_large, clean_ops, clean_plan, clean_recipe, clean_versions, text_table
from data_cleaning.clean_apply import Column
from ingestion.file_reader import LARGE_FILE_THRESHOLD_BYTES
from llm import gate, resilience
from storage import cleaning_decisions, cleaning_help, cleaning_lists, cleaning_work, job_queue, local_store, policy, versions

EXAMPLES = 5
MOST_ANSWERS = 300
MISSING = "The stored file of this dataset is missing or was changed outside the app. Upload it again."
NOT_YOURS = "Only the person who added this data decides about its cleaning. If that person is not there, an owner of the workspace can."
NOT_YET = "This file is large, and nobody looked at its cleaning yet. The person who added it can open this page."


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
    before: dict                # {column: how it is now}, of the last one that was asked about

    @property
    def table(self):
        return self.look.table


def _state(space, dataset) -> _State:
    data = local_store.load(dataset.url, space)
    if data is None:
        raise Refused(MISSING)
    return state_of(data, dataset.name, cleaning_decisions.decided(space, dataset.id), _known(space, dataset), dataset.created_at)


def _known(space, dataset) -> clean_plan.Known:
    return clean_recipe.context(space, dataset) or clean_plan.Known()


def state_of(data: bytes, filename: str, answers: dict, known: clean_plan.Known, day) -> _State:
    """Follows from the file and the answers alone: here for a small file, in a process of its own for a large one (clean_large.py)."""
    try:
        table = clean_engine.read(data, filename, answers, day)
    except text_table.Unreadable as e:
        raise Refused(str(e)) from None
    look = clean_plan.Look(table, answers)
    sha = hashlib.sha256(data).hexdigest()
    return _State(data, sha, look, answers, clean_engine.with_plan(data, sha, table, clean_plan.plan(table, answers, look, known=known)), known, {})


# ── what a choice would do ───────────────────────────────────────────────────

def _column(s: _State, name: str, ops: list) -> clean_apply.Result:
    """One column with the operations that change it, and the columns that these read. Its rows are all rows of the file."""
    ours = [o for o in ops if name in o.columns]
    others = {c for o in ours for c in o.uses} - {name}
    ours += [o for o in ops if len(o.columns) == 1 and o.columns[0] in others and not o.uses - set(o.columns)]
    return clean_apply.run_columns({n: s.table.cells[s.look.names.index(n)] for n in (name, *sorted(others))}, ours, count=False)


def _hash(column: Column, coded=None) -> str:
    codes, texts = coded or clean_apply._texts(column)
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
    after = _column(s, name, ops)
    if name not in s.before:                    # once for all choices about it
        s.before.clear()
        old = _column(s, name, s.now.ops).columns[name]
        s.before[name] = old, clean_apply._texts(old)
    new, (old, (oc, ot)), raw = after.columns[name], s.before[name], s.table.cells[s.look.names.index(name)]
    nc, nt = coded = clean_apply._texts(new)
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
    out = {"kind": new.kind, "cells": int(other.sum()), "blank": int(((a == "") & (raw != "")).sum()), "examples": examples, "after": _hash(new, coded)}
    if more := [c for c in after.columns if c not in s.look.names]:
        out["more"] = more
    side = after.columns[after.sides[name]].values if name in after.sides else np.full(len(raw), "", dtype=object)
    if ((a == "") & (raw != "") & (side == "")).any():
        out["beside"] = False                           # not every text is in the table still, only in the uploaded file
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
    chosen = s.answers.get(q.id, "") == key
    which = {r for o in _offered(s, q, key) if o.name == "set_aside_rows" for c in o.params["where"] for r in c["value"]} or set(q.rows)          # the first ones or the later ones
    if q.rule == "exact_copies":                        # a row that something else takes out leaves its copy alone
        which = set(clean_plan.copies(s.table.cells, sorted({*here, *(r for r, why in s.now.result.aside if why == "copy")})))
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
    return {"rows": sum(1 for r in which if chosen or r in here), "sums": sums[:5], "examples": examples}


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
            "chosen": chosen, "seen": hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest(), "_after": {c["key"]: c.get("after") for c in choices}, "_rows": {c["key"]: c.get("rows", 0) for c in choices}, "_aside": len(s.now.result.aside) if s.now.result else 0}


def _step(s: _State, op: clean_ops.Op, on: bool, effect: Optional[clean_ops.Effect]) -> dict:
    e = effect or clean_ops.Effect()
    said = [s.sha, clean_engine.ENGINE, op.to_dict(), on, e.to_dict()]
    fixed = op.name in ("use_layout", "name_columns")
    return {"question": clean_plan.step_of(op, s.table.place), "rule": op.name, "column": op.columns[0] if op.columns else "", "words": clean_ops.sentence(op), "count": e.changed + e.aside, "blank": e.blanks, "unread": e.unread,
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


def _compared(old, s: _State) -> dict:
    """For a dataset that the cleaning from before made: what becomes other when the new one takes over."""
    new = s.now.result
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


def not_compared(s: _State) -> dict:
    """The table in use was altered outside the app."""
    return {"rows": [len(s.now.result.rows)] * 2, "columns": [], "count": 1, "damaged": True}


def present(space, dataset, data: bytes):
    """The table that the app uses for this dataset now."""
    if dataset.version is not None and not dataset.version.is_original:
        return versions.load(space, dataset.version)
    return _rule_cleaned(data, dataset.name)


def _rule_cleaned(data: bytes, filename: str):
    from data_cleaning.cleaning import rule_based_clean
    from ingestion.file_reader import read_tabular_file
    from storage import cache_layer
    return cache_layer.cached_rule_clean(read_tabular_file(data, filename), data, rule_based_clean)[0]


def _found(s: _State) -> dict:
    waits, done, steps = _cards(s)
    return {"waits": waits, "done": done, "steps": steps, "stopped": "" if s.now.verdict.ok else " ".join(w for _, w in s.now.verdict.problems[:3]),
            "columns": clean_ai.evidence(s.look),               # for ask_ai(); the page does not get it
            "said": [{"rule": f.rule, "column": f.column, "count": f.count, "words": f.words, "failed": f.result == "failed"} for f in s.now.plan.findings]}


def found_in(s: _State, old, filename: str) -> dict:
    """The same for a large file, as it is kept until the page is opened. `old`: the table that is used now, None for the file as it came."""
    out = _found(s)
    if s.now.verdict.ok:
        if old is None and not raw_until_now(len(s.data), filename):
            old = _rule_cleaned(s.data, filename)
        out["compared"] = {"rows": [len(s.table), len(s.now.result.rows)], "columns": [], "count": 1, "first": True} if old is None else _compared(old, s)
    return out


def raw_until_now(size: int, filename: str) -> bool:
    """A file that was used as it came, without any cleaning."""
    return size > LARGE_FILE_THRESHOLD_BYTES and filename.lower().endswith((".csv", ".txt"))


def remember(space, dataset, found: dict) -> None:
    """A decision can only name a card that was shown."""
    # as long as it is not known which line holds the names, a “name” can be a value of the first row: it is not kept
    unsure = any(x["key"] == "header:0" for c in found["waits"] for x in c["choices"])
    rows = [cleaning_decisions.Shown(c["question"], c["rule"], "" if unsure else c["column"], c["count"], c["seen"], waits) for part, waits in (("waits", True), ("done", False), ("steps", False)) for c in found[part] if not c.get("fixed")]
    cleaning_decisions.shown(space, dataset.id, rows, clean_engine.ENGINE, every=True)


def page(space, dataset) -> dict:
    """str keys only, ready for the browser. Examples hold values of the file: they go to members of the workspace and nowhere else."""
    if clean_large.is_large(_size(space, dataset)):
        return _large_page(space, dataset)
    s = _state(space, dataset)
    found = _found(s)
    remember(space, dataset, found)
    if not _is_new(dataset.version) and s.now.verdict.ok:
        try:
            found["compared"] = _compared(present(space, dataset, s.data), s)
        except versions.Damaged:                # it cannot be compared, and the way back to an earlier one is on this page
            found["compared"] = not_compared(s)
    return _page(space, dataset, found)


def _page(space, dataset, found: dict) -> dict:
    hidden = lambda cards: [{k: v for k, v in c.items() if not k.startswith("_")} for c in cards]
    help_ = _help(space, found)
    for c in found["waits"]:
        if (key := help_["choices"].get(c["question"])) in {x["key"] for x in c["choices"]}:
            c["suggested"] = key
    out = {"right": cleaning_decisions.right(None, space, dataset.id), "help": {k: v for k, v in help_.items() if k != "choices"}, "new": _is_new(dataset.version), "stopped": found["stopped"],
           "waiting": _grouped(hidden(found["waits"])), "answered": hidden(found["done"]), "steps": _steps_grouped(found["steps"]),
           "versions": _versions(space, dataset), "said": found["said"]}
    if not out["new"] and "compared" in found:
        out["compared"] = found["compared"]
    return out


# ── one call to the AI ───────────────────────────────────────────────────────

NO_ANSWER = "The AI did not answer. The questions are the same without it, and it is not asked again about files with these columns."
NOTHING_FOR_IT = "No open question here is one that the AI can help with."
ASKING_S = 180


class _OnlyOnce(resilience.UserFacingError):
    """There was a call for this layout already."""


def _level(space) -> str:
    """The privacy level, or "" when it cannot be read: then nothing is offered, and the gate says why nothing is sent."""
    try:
        return policy.read(space).level
    except Exception as e:  # noqa: BLE001
        print(f"[cleaning] the policy could not be read: {type(e).__name__}", flush=True)
        return ""


def _help(space, found: dict) -> dict:
    """{"state": "" (nothing to ask), "offer", "asking", "done" or "failed", "roles", "choices"} for the page. Looking costs no call."""
    out = {"state": "", "roles": [], "choices": {}}
    if not found.get("columns"):
        return out
    there = cleaning_help.get(space, clean_ai.layout(found["columns"]))
    if there is None or there.state == "free":
        level = _level(space)
        if found["waits"] and level in (gate.STANDARD, gate.STRICT) and clean_ai.packet(found["columns"], found["waits"], level == gate.STANDARD)[0]:
            out["state"] = "offer"
        return out
    age = (dt.datetime.now(dt.timezone.utc) - there.asked_at).total_seconds()
    out["state"] = "failed" if there.state == "asking" and age > ASKING_S else there.state
    names = {c["name"] for c in found["columns"]}
    out["roles"] = [{"column": c, "role": clean_ai.ROLES[r]} for c, r in there.suggestion.get("roles", {}).items() if c in names and r in clean_ai.ROLES]
    out["choices"] = there.suggestion.get("choices", {})
    return out


def _to_ask(space, dataset) -> dict:
    """The cards and columns, as the page shows them."""
    if not clean_large.is_large(_size(space, dataset)):
        return _found(_state(space, dataset))
    look = cleaning_work.look(space, dataset.id, _about(space, dataset, cleaning_decisions.decided(space, dataset.id), _known(space, dataset)))
    if look is None or look.found is None:
        raise Changed()
    return look.found


def ask_ai(space, dataset, call) -> None:
    """`call(text, first)` asks the model once; first() runs right before a call is made and refuses a second one. The privacy rules for this dataset are set by the caller.
    Raises UserFacingError when nothing was sent. What the reply says is kept, and nothing of it is applied."""
    if not cleaning_decisions.right(None, space, dataset.id):
        raise Refused(NOT_YOURS)
    found = _to_ask(space, dataset)
    signature = clean_ai.layout(found["columns"])
    there = cleaning_help.get(space, signature)
    if there is not None and there.state != "free":
        return                                              # known: the page has what was said, or that nothing was
    from llm import llm_provider                    # here: the process of a large file loads this module too, and has nothing to do with a provider
    text, asked = clean_ai.packet(found["columns"], found["waits"], _level(space) == gate.STANDARD) if found["waits"] else (None, None)
    if text is None:
        raise Refused(NOTHING_FOR_IT)
    mine = []

    def first() -> None:
        if mine or not cleaning_help.claim(space, signature, dataset.id):
            raise _OnlyOnce(NO_ANSWER)
        mine.append(True)
    state, said = "failed", {}
    try:
        raw = call(text, first)
        state, said = "done", clean_ai.understood(raw, asked)
    except _OnlyOnce:
        pass
    except (gate.NotSent, llm_provider.DailyLimitReached, llm_provider.CannotCount, resilience.ProviderUnavailable):
        state = "free"                                      # refused before anything was sent
        raise
    except Exception as e:  # noqa: BLE001 - the kind of error for the log, never the text
        if not mine:
            raise
        print(f"[cleaning] the AI did not help: {type(e).__name__}", flush=True)
    finally:
        if mine:
            cleaning_help.end(space, signature, state, said)


# ── a large file: a job works it out (jobs/cleaning_job.py) ──────────────────

def _size(space, dataset) -> int:
    path = local_store.path_of(dataset.url, space)
    if path is None:
        raise Refused(MISSING)
    return os.path.getsize(path)


def _mine(dataset):
    """The id of the version that is used now, None for the file as it came."""
    return dataset.version.id if dataset.version is not None and not dataset.version.is_original else None


def _about(space, dataset, answers: dict, known) -> str:
    """What a look depends on. Another file, answer, version or set of rules needs another look."""
    said = [dataset.file_sha256, clean_engine.ENGINE, str(_mine(dataset)), sorted(answers.items()), list(known)]
    return hashlib.sha256(json.dumps(said, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def order(space, dataset, work) -> tuple:
    """-> (what the process is told, the version that is used now)"""
    path = local_store.path_of(dataset.url, space)
    if path is None:
        raise Refused(MISSING)
    answers, known = cleaning_decisions.decided(space, dataset.id), _known(space, dataset)
    if _about(space, dataset, answers, known) != work.about:
        raise Changed()
    old, now = None, dataset.version
    if work.answers is None and _mine(dataset) is not None and not _is_new(now):
        old = (os.path.join(versions.folder(space), os.path.basename(now.path)), now.sha256)
    cards = None if work.answers is None else {a["question"]: a["card"] for a in work.answers}
    return clean_large.Order(path, dataset.name, dataset.file_sha256, answers, tuple(known), dataset.created_at, work.answers, cards, old), _mine(dataset)


def _large_page(space, dataset) -> dict:
    """What the job found, or how far it is: {"working": {...}}. Opening the page starts the job."""
    about = _about(space, dataset, cleaning_decisions.decided(space, dataset.id), _known(space, dataset))
    work = cleaning_work.newest(space, dataset.id)
    if cleaning_work.is_open(work):
        return _working(space, work)
    look = cleaning_work.look(space, dataset.id, about)
    if look is not None and look.found is not None:
        problem = work.problem if work.about == about and work.answers is not None else ""           # the last Apply was stopped, and this is as it was
        return {**_page(space, dataset, look.found), "problem": problem}
    if look is not None and look.problem:
        raise Refused(look.problem)
    if not cleaning_decisions.right(None, space, dataset.id):           # what the page shows to whoever decides is made for whoever decides
        raise Refused(NOT_YET)
    work, _ = cleaning_work.start(space, dataset.id, about)
    return _working(space, work)


def look_again(space, dataset) -> None:
    """After a look that failed."""
    if clean_large.is_large(_size(space, dataset)) and cleaning_decisions.right(None, space, dataset.id):
        cleaning_work.start(space, dataset.id, _about(space, dataset, cleaning_decisions.decided(space, dataset.id), _known(space, dataset)))


def _working(space, work) -> dict:
    state = job_queue.get(space, str(work.job)).state
    return {"right": "", "working": {"job": str(work.job), "applies": work.answers is not None, "status": state.status, "elapsed": state.elapsed, "before": state.before or 0,
                                     "worker": state.status == "running" or job_queue.worker_is_running()}}


def _large_apply(space, dataset, answers: list) -> dict:
    about = _about(space, dataset, cleaning_decisions.decided(space, dataset.id), _known(space, dataset))
    work = cleaning_work.look(space, dataset.id, about)
    if work is None or work.found is None:
        raise Changed()
    there = _on_the_page(work.found["waits"], work.found["done"], work.found["steps"])
    _all_offered(answers, there)
    started, ours = cleaning_work.start(space, dataset.id, about, [{**a, "card": {k: v for k in ("column", "words", "chosen", "_after", "_rows", "_aside") if (v := there[a["question"]].get(k)) is not None}} for a in answers])
    if not ours:
        raise Changed()
    return {"applied": 0, "waiting": 0, "working": str(started.job)}


def _on_the_page(waits: list, done: list, steps: list) -> dict:
    return {c["question"]: c for c in [*waits, *done, *(x for x in steps if not x["fixed"])]}


def _all_offered(answers: list, there: dict) -> None:
    for a in answers:
        card = there.get(a["question"])
        if card is None or card["seen"] != a["seen"]:
            raise Changed()
        if a["choice"] not in ({c["key"] for c in card["choices"]} if "choices" in card else {clean_plan.OFF, clean_plan.ON}):
            raise Refused("That choice is not offered.")
    if len(answers) > 1 and any(a["choice"].startswith(("sheet:", "header:")) for a in answers):
        raise Refused("Which sheet or line is used changes the other questions. Apply that answer alone, and then the others.")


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
    if clean_large.is_large(_size(space, dataset)):
        return _large_apply(space, dataset, answers)
    s = _state(space, dataset)
    there = _on_the_page(*_cards(s))
    _all_offered(answers, there)
    given = {**s.answers, **{a["question"]: a["choice"] for a in answers}}
    cleaned = clean_engine.clean(s.data, dataset.name, given, s.known, dataset.created_at)
    kept = lambda conn: cleaning_decisions.decide(conn, space, dataset.id, [(a["question"], a["choice"], a["seen"]) for a in answers], right)
    before = dataset.version.id if dataset.version is not None and not dataset.version.is_original else None
    try:
        as_shown(cleaned, answers, there)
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
        answers = made.answers if made is not None else {} if there[number].is_original else None                 # as it came, nothing was answered yet
        versions.use(space, dataset.id, there[number].id, there[instead].id, also=lambda conn: answers is not None and cleaning_decisions.restore(conn, space, dataset.id, answers, right))
    except (versions.Refused, versions.Gone):
        raise Changed() from None


def _versions(space, dataset) -> list:
    return [{"number": v.number, "words": v.words, "at": v.created_at.isoformat(timespec="seconds"), "now": dataset.version is not None and v.id == dataset.version.id} for v in versions.history(space, dataset.id)]


def as_shown(cleaned, answers: list, there: dict) -> None:
    """What comes out is what the cards promised: every answer counts, no more rows go than were shown, and the column of a single answer is the one of its card."""
    stop = lambda words: clean_versions.NotSaved(f"Cleaning was stopped and nothing was changed. {words}")
    if cleaned.result is None or not answers:
        return
    known = {q.id for q in cleaned.plan.answered}
    lost = [there[a["question"]] for a in answers if a["question"] not in known and not a["question"].startswith("step:")]
    if lost:                                                # “pune” joined with “Pune”, and two rows are not nearly the same any more. No fault of the cleaning: nothing is recorded
        raise Refused(f"Nothing was changed. With your other answers this question is not there any more: “{lost[0]['words'][:200]}” Leave it out, apply the others, and look again.")
    if any(a["choice"].startswith(("sheet:", "header:")) for a in answers):
        return                                              # another table: its own questions come next
    cards = [there[a["question"]] for a in answers]
    rows = [(c.get("_rows") or {}).get(a["choice"], 0) for c, a in zip(cards, answers)]
    out, before = len(cleaned.result.aside), cards[0].get("_aside")
    if before is not None and out > before + sum(rows):
        raise stop("More rows would be set aside than were shown.")
    if before is not None and len(answers) == 1 and rows[0] and not cards[0].get("chosen") and out != before + rows[0]:
        raise stop("Not the rows that were shown would be set aside.")
    by_column = defaultdict(list)
    for a, c in zip(answers, cards):
        by_column[c["column"]].append(a)
    for name, given in by_column.items():                   # two answers about one column were not on one card
        want = (there[given[0]["question"]].get("_after") or {}).get(given[0]["choice"])      # a step that is switched off has no picture of after
        if not name or len(given) > 1 or want is None or len(cleaned.result.aside):
            continue
        if name not in cleaned.result.columns or _hash(cleaned.result.columns[name]) != want:
            raise stop(f"`{name}` would not become what was shown.")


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
