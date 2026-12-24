"""
clean_large.py - the cleaning of a file that is too large for a request, in a process of its own (section 15 of docs/design/cleaning-engine.md).

    is_large(size)                           from here on a job does it (jobs/cleaning_job.py)
    run(order, place, still) -> dict         what the process found or made. Stopped with a sentence. `still()` is asked all the time and raises to stop it

The process gets the path of the file and the answers, and nothing of the app: no key, no database. The operating system holds its memory limit.
It does exactly what a request does with a small file (clean_review.py), so the result cannot depend on the size. What it makes is one file in the
workspace's folder with the ending of unfinished files. Whoever stops it removes that file, and the start of the app removes what a crash left.
"""
from __future__ import annotations

import hashlib
import json
import multiprocessing as mp
import os
import threading
import time
from typing import Callable, NamedTuple, Optional

AS_A_JOB = 5 * 1024 * 1024
TRAIL_UP_TO = 15 * 1024 * 1024          # the list of every changed cell is worked out in a request
MEMORY_MB = 4608                        # as for questions about large files (sandbox_limits.LARGE_FILE_MEMORY_MB)
MOST_SECONDS = 45 * 60
ASK_EVERY_S = 1.0
PART = ".part"

NO_MEMORY = "This file needs more memory than a cleaning may use, so nothing was changed. A file with fewer columns or rows can be cleaned."
NO_TIME = "The cleaning of this file took too long and was stopped. Nothing was changed."
NOT_DONE = "The cleaning of this file could not be finished. Nothing was changed."


class Stopped(RuntimeError):
    """str(e) is written for the user. Nothing was changed. `by_check`: the second computation did not agree."""

    def __init__(self, words: str, by_check: bool = False):
        super().__init__(words)
        self.by_check = by_check


class Order(NamedTuple):
    path: str
    filename: str
    sha256: str
    answers: dict                       # as they are now
    known: tuple                        # clean_plan.Known: what a recipe says
    day: object
    chosen: Optional[list] = None       # what was chosen on the page. None: only a look
    cards: Optional[dict] = None        # {question: the card that was on the page}
    old: Optional[tuple] = None         # (path, sha256) of the table that is used now, when it is not the uploaded file


def is_large(size: int) -> bool:
    return size > AS_A_JOB


# ── in the process ───────────────────────────────────────────────────────────

def _work(order: Order, place: str) -> dict:
    from data_cleaning import clean_engine, clean_review, clean_versions
    from storage import versions
    with open(order.path, "rb") as fh:
        data = fh.read()
    if hashlib.sha256(data).hexdigest() != order.sha256:
        return {"refused": "The stored file of this dataset is missing or was changed outside the app. Upload it again."}
    from data_cleaning.clean_plan import Known
    known = Known(*order.known)
    try:
        if order.chosen is None:
            s = clean_review.state_of(data, order.filename, order.answers, known, order.day)
            old = None if order.old is None else versions.read_table(*order.old)
            out = clean_review.found_in(s, old, order.filename)
            if order.old is not None and old is None and "compared" in out:
                out["compared"] = clean_review.not_compared(s)
            return {"found": out}
        given = {**order.answers, **{a["question"]: a["choice"] for a in order.chosen}}
        cleaned = clean_engine.clean(data, order.filename, given, known, order.day)
        clean_review.as_shown(cleaned, order.chosen, order.cards)
        del data
    except clean_review.Refused as e:
        return {"refused": str(e)}
    except clean_versions.NotSaved as e:
        return {"stopped": str(e), "by_check": True}
    problem = clean_versions.problem_of(cleaned, order.sha256)
    if problem:
        return {"stopped": problem, "by_check": True}
    from data_cleaning import notice
    out = {"made": clean_versions.record_of(cleaned, True, given)._asdict(), "status": cleaned.verdict.status, "waiting": len(cleaned.plan.questions), "state": notice.packed_new(cleaned)}
    from data_cleaning import clean_recipe
    out["recipe"] = clean_recipe.make(cleaned, given)               # with the values of private columns: clean_recipe.learn() takes them out
    table = cleaned.frame()
    del cleaned
    out.update(rows=len(table), columns=len(table.columns))
    with open(f"{place}.table{PART}", "wb") as fh:
        versions.write_table(table, fh)
        fh.flush()
        os.fsync(fh.fileno())
    return out


def _end_with(parent) -> None:
    """The program that started this one may be killed. Nobody would remove what this one goes on to make."""
    def look() -> None:
        while parent.is_alive():
            time.sleep(1.0)
        _remove(_end_with.place)
        os._exit(3)
    threading.Thread(target=look, daemon=True).start()


def _process(order: Order, place: str, memory_mb: int) -> None:
    from execution.sandbox_limits import _harden_worker_process
    _harden_worker_process(memory_mb)
    _end_with.place = place
    try:
        _end_with(mp.parent_process())
        out = _work(order, place)
    except MemoryError:
        out = {"stopped": NO_MEMORY}
    except Exception as e:  # noqa: BLE001 - the log gets the kind of error, never a value
        print(f"[cleaning] a large file: {type(e).__name__}", flush=True)
        # without memory a library cannot be loaded and a thread cannot be started either
        out = {"stopped": NO_MEMORY if isinstance(e, ImportError) or any(w in str(e).lower() for w in ("memory", "new thread")) else NOT_DONE}
    with open(place + PART, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)


# ── around it ────────────────────────────────────────────────────────────────

def _remove(place: str) -> None:
    for name in (place + PART, f"{place}.table{PART}"):
        try:
            os.remove(name)
        except OSError:
            pass


def _start(process) -> None:
    """With one thread for matrices, which this work does not use: each of them takes 30 MB of the memory limit from the start."""
    before = {k: os.environ.get(k) for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS")}
    os.environ.update(dict.fromkeys(before, "1"))
    try:
        process.start()
    finally:
        for k, v in before.items():
            os.environ.pop(k, None) if v is None else os.environ.update({k: v})


def run(order: Order, place: str, still: Callable[[], None], memory_mb: int = MEMORY_MB, seconds: float = MOST_SECONDS) -> dict:
    """`place`: a path without ending in the folder of the workspace. The table is in <place>.table.part afterwards, and belongs to the caller."""
    os.makedirs(os.path.dirname(place), exist_ok=True)
    process = mp.get_context("spawn").Process(target=_process, args=(order, place, memory_mb), daemon=True)
    until = time.monotonic() + seconds
    kept = False
    try:
        _start(process)
        while process.is_alive():
            process.join(ASK_EVERY_S)
            still()
            if time.monotonic() > until:
                raise Stopped(NO_TIME)
        try:
            with open(place + PART, encoding="utf-8") as fh:
                out = json.load(fh)
        except (OSError, ValueError):               # it was ended from outside: that is what a memory limit looks like
            print(f"[cleaning] the process of a large file ended with {process.exitcode}", flush=True)
            raise Stopped(NO_MEMORY) from None
        if out.get("stopped"):
            raise Stopped(out["stopped"], bool(out.get("by_check")))
        kept = True
        os.remove(place + PART)
        return out
    finally:
        if process.is_alive():
            process.kill()
            process.join(10)
        if not kept:
            _remove(place)
