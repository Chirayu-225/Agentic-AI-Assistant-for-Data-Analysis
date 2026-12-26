"""
calculate.py - a calculation for an AI program outside of this app: the closed plan of analysis/query_plan.py, within the rules of
summaries.py, computed twice, saved in History, and given with the link to it.

    calculate(caller, dataset_id, plan)

It is saved so that a person can compare what the AI program says with what was computed. One at a time for each person, and an answer
after at most MOST_S seconds. A calculation that takes longer gives nothing and is not saved, but keeps the person's turn until it ends.
"""
from __future__ import annotations

import contextvars
import json
import queue
import threading
import uuid

import psycopg

from audit import audit_log
from data_cleaning import notice
from outside import leaving, open_points, summaries
from outside.files import CHANGED, NO_DATASET, link, opened
from outside.leaving import COUNTS, FIGURES, NAMES, NotGiven, Own, says
from security import clean_text
from security.secret_text import without_secrets
from storage import given_outside, in_use, saved, work_locks

MOST_S = 30
MOST_PLAN = 10_000              # characters
ONE_FILE = ("This file is about people and belongs together with other files, as newer data of a regular table, a cleaned version or the result of a join. Of such files only the first "
            "one that was asked for figures gives any: two of them could be compared, and the difference can be a single person. Open the app for this one.")
TOO_LONG = "This calculation is too long. Ask for less at once."
BUSY = "Another calculation for you is still running. Wait until it has ended."
TOO_SLOW = f"This calculation took longer than {MOST_S} seconds, so nothing was given. Ask for less, or open the app."
CHECKED, ONCE = Own("calculated twice with the same result"), Own("calculated once: the second calculation could not be done")
UNKNOWN = Own("calculated, but a condition asks for a text that no row has: see the notes")
_WORDS = {"count": "number", "count_distinct": "number of different values", "sum": "sum", "avg": "average", "median": "middle value", "min": "smallest value", "max": "largest value"}


def _in_time(space, work):
    """work() beside this request, with its settings, in the person's only turn."""
    settings, said = contextvars.copy_context(), queue.Queue(1)

    def run():
        try:
            with in_use.working(space), work_locks.exclusive("outside_calculation", space.person, 0) as turn:
                out = NotGiven(BUSY, "busy") if turn is None else work()
        except BaseException as e:
            out = e
        said.put(out)
    threading.Thread(target=lambda: settings.run(run), daemon=True, name="outside calculation").start()
    try:
        out = said.get(timeout=MOST_S)
    except queue.Empty:
        raise NotGiven(TOO_SLOW, "time") from None
    if isinstance(out, in_use.BeingDeleted):
        raise NotGiven(NO_DATASET, "not_found")
    if isinstance(out, BaseException):
        raise out
    return out


def _title(plan) -> str:
    """What was calculated, without the values of the conditions."""
    figures = [_WORDS[i.agg] + (f" of {i.column}" if i.column else " of rows") for i in plan.select if i.agg]
    return ", ".join(figures[:3]) + (" and more" if len(figures) > 3 else "") + (" for each " + ", ".join(plan.group_by) if plan.group_by else "") + (", with conditions" if plan.filters else "")


def _body(found: summaries.Summary, program: str, cleaning: list) -> str:
    """In the form of an answer on the page (analysis_service.run_analysis)."""
    names = found.groups + found.figures
    one = not found.groups and len(found.figures) == 1 and len(found.rows) == 1
    how = ("NOT cross-checked: a condition asks for a text that no row has" if found.unknown else "cross-checked by an independent second computation" if found.checked
           else "NOT cross-checked: the second computation could not run")
    return without_secrets(json.dumps({
        "success": True, "resultType": "scalar" if one else "table", "resultData": found.rows[0][0] if one else [dict(zip(names, r)) for r in found.rows], "totalRowCount": found.total,
        "code": found.sql, "method": "query_plan", "basis": f"Computed from a validated query plan, run as parameterised SQL and {how}", "resultRows": found.total,
        "verification": {"status": "verified" if found.checked and not found.unknown else "unverified"}, "plan": found.plan.to_dict(), "notes": found.notes, "program": program, "cleaning": cleaning}, ensure_ascii=False, default=str))


def calculate(caller, dataset_id: str, plan: dict):
    space = caller.space
    leaving.refuse_unless(space, NAMES, COUNTS, FIGURES)
    text = json.dumps(plan, default=str, ensure_ascii=False)
    if len(text) > MOST_PLAN:
        raise NotGiven(TOO_LONG, "too_large")
    if text != text.encode("utf-8", "replace").decode():             # half a letter, which no file can hold
        raise NotGiven(summaries.DID_NOT_RUN, "calculation")

    def work():
        with opened(space, dataset_id) as t:
            def mine(take: bool) -> None:
                state = given_outside.first(space, t.dataset, take)
                if state != given_outside.YES and (t.guarded or state != given_outside.OTHER):
                    raise NotGiven(*{given_outside.OTHER: (ONE_FILE, "one_file"), given_outside.CHANGED: (CHANGED, "changed")}.get(state, (leaving.UNREADABLE, "not_a_member")))

            def still(figure, columns):
                mine(True)                                      # asked, whatever the answer will be: a refusal tells something too
                return given_outside.columns(space, t.dataset, figure, columns)
            mine(False)                                         # before anything is said about the file
            found = summaries.summarise(plan, t.frame, t.private, t.guarded, still)
            mine(True)
            return t.dataset, found, t.alone
    dataset, found, alone = _in_time(space, work)
    leaving.refuse_unless(space, NAMES, COUNTS, FIGURES)                    # an owner may have changed the switch meanwhile
    audit_log.bind(filename=dataset.name[:80], dataset_id=str(dataset.id))
    used = notice.used_columns({"plan": found.plan.to_dict(), "method": "query_plan"}, ())
    cleaning, on_the_page = open_points.of_table(space, dataset, alone, used), notice.of(space, dataset).about(used)
    leaving.refuse_unless(space, NAMES, COUNTS, FIGURES)
    item = uuid.uuid4()
    try:
        saved.save_result(space, item, saved.OUTSIDE, without_secrets(_title(found.plan)), _body(found, clean_text.clean(caller.name)[0], [{"name": dataset.name, **on_the_page}] if on_the_page else []), [saved.source_of(dataset)], token=caller.token_id)
    except (psycopg.errors.ForeignKeyViolation, in_use.BeingDeleted):
        raise NotGiven(NO_DATASET, "not_found") from None                   # deleted meanwhile
    except psycopg.errors.InsufficientPrivilege:                            # not a member any more, or only a viewer now
        raise NotGiven(leaving.UNREADABLE, "not_saved") from None
    return says({"dataset": dataset.name, "version": dataset.version.number if dataset.version else 1, "columns": found.groups + found.figures, "rows": found.rows, "row_count": found.total,
                 "checked": UNKNOWN if found.unknown else CHECKED if found.checked else ONCE, "notes": [Own(n) for n in found.notes], "plan": found.plan.to_dict(), "cleaning": cleaning, "page": link(space, f"/history/result/{item}")}, NAMES, COUNTS, FIGURES)
