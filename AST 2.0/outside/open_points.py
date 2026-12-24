"""
open_points.py - what an AI program outside of this app is told about open points in the cleaning of a dataset (section 13 of docs/design/cleaning-engine.md).

    of_list(space, datasets, hidden)         {id: how many points are open, or None}, from what is kept already. Nothing is worked out for a list
    of_table(space, table, columns)          {"open_points", "touching", "columns", "note"} for a dataset, or for a figure made from `columns`
    of_answer(space, saved answer)           a fixed sentence, or None

Numbers, names of columns and fixed sentences. Never a value, an example, the kind of a point, or a name of a person.
Of a file whose number of rows is not given either, because it could be compared with another one about the same people, the sentence is
always the same: whether two rows are nearly equal can hang on one person.
Nothing can be approved here, and looking does not count as a person having seen a question.
"""
from __future__ import annotations

from typing import Iterable, Optional

from data_cleaning import notice
from outside.leaving import Own
from storage import cleaning_states, datasets, given_outside, policy

IN_THE_APP = Own("What is open in the cleaning of this data is only shown in the app.")
SAY_IT = Own("Points in the cleaning of this data are open: a person has to decide them in the app. Say so with every figure from it.")
TOUCHES = Own("Points in the cleaning of this data are open, and some touch the columns that were used here: the figure can change when a person decides them in the app. Say so with the figure.")
ELSEWHERE = Own("Points in the cleaning of this data are open, but none touches the columns that were used here.")
CHECKS = Own("Some checks of this data could not be done, or its last cleaning was stopped. Say so with every figure from it, and that the app shows more.")
OF_THE_LIST = Own("open_points is how many questions about the data wait for a person in the app. No tool can answer them. Without a number it is not known here.")
OF_AN_ANSWER = Own("Points in the cleaning of the data behind this answer are open now. Say so with the figure. The app shows them.")
MOST_NAMED = 20


def of_list(space, found: list, hidden: Iterable[str]) -> dict:
    hidden = set(hidden)
    kept = cleaning_states.of_current(space, notice.ENGINE)
    out = {}
    for d in found:
        state = None if str(d.id) in hidden else kept.get(str(d.id))
        now = notice.from_state(space, d, d.version, state) if state is not None else None
        out[d.id] = None if now is None or now.unknown else len(now.open)
    return out


def _is_said(now: notice.Notice) -> bool:
    return bool(now.failed or now.not_cleaned or now.unknown or now.stopped)


def of_table(space, dataset, alone: bool, columns: Optional[Iterable[str]] = None) -> dict:
    if alone:
        return {"open_points": None, "note": IN_THE_APP}
    now = notice.of(space, dataset)
    if now.unknown:
        return {"open_points": None, "note": CHECKS}
    out = {"open_points": len(now.open)}
    if columns is not None and now.open:
        touching = now.touching(columns)
        out |= {"touching": len(touching), "columns": sorted({o.column for o in touching if o.column})[:MOST_NAMED], "note": TOUCHES if touching else ELSEWHERE}
    elif now.open:
        out["note"] = SAY_IT
    if _is_said(now):
        out["note"] = Own(f"{out['note']} {CHECKS}") if "note" in out else CHECKS
    return out


def of_answer(space, used: list) -> Optional[Own]:
    """Whichever points they are would tell what was asked, and that is not always given."""
    ids = list(dict.fromkeys(str(u.dataset_id) for u in used))
    if not ids:
        return None
    reports, closed = policy.reports(space, ids), given_outside.counts_closed(space)
    if any(i in closed or (reports.get(i) or "high") == "high" for i in ids):
        return IN_THE_APP
    for i in ids:
        there = datasets.get(space, i)
        now = notice.of(space, there) if there is not None else None
        if now is not None and not now.is_empty:
            return OF_AN_ANSWER if now.open else CHECKS
    return None
