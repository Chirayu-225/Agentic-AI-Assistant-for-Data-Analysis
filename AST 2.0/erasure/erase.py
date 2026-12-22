"""
erase.py - deleting one item or a whole account, for good, and finishing a deletion that a stop interrupted.

    dataset, document, answer, result    delete one item of a user. False: this user has no such item
    everything(user_id)                  deletes the account with all that belongs to it
    resume()                             at start-up: finishes what a stop left behind

THE ORDER, for one item
    1. one transaction deletes the rows, erases the details of the audit entries and notes in `erasures` which files must go
    2. each noted file is removed, and its note is cleared
and for an account
    1. the account is marked as being erased: requests and sign-ins are refused from here on
    2. running work is stopped, the memory is cleared, the document index is closed
    3. one transaction deletes the account with every row and notes its folder
    4. the folder is removed, and the note is cleared
A stop before the transaction of an account leaves the mark, a later one leaves the note. resume() looks for both.

A file that is still in use (Windows does not let go of it) is tried again in the background until it is gone.

What goes with an item, in words for the confirmation, is in goes_with.py; it uses the same plan_document() as the deletion.
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field

from analysis import profiler
from audit import audit_ledger, audit_log
from auth import accounts
from llm import llm_provider
from rag import index_jobs
from security import rate_limiter
from storage import cache_layer, database, datasets, documents, in_use, local_store, result_store, saved, session_cache

WAIT_S = 20.0            # how long a deletion waits for running work to end
RETRY_S = (1, 2, 5, 10, 30, 60)
_USER = r"users/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
_NOTE = re.compile(_USER + r"(?:/(chroma|(?:uploads|versions|results)/[0-9a-f-]{32,36}\.(?:bin|parquet)))?")


class Busy(RuntimeError):
    """str(e) is written for the user."""

    def __init__(self):
        super().__init__("This document is being indexed right now. Try again in a moment.")


# ── one item ─────────────────────────────────────────────────────────────────

def dataset(owner, dataset_id: str) -> bool:
    found = datasets.get(owner, dataset_id)
    if found is None:
        return False

    def rows(conn) -> bool:
        if found.source == "document_table":
            documents.forget_table(conn, owner, documents.list_all(owner, limit=None)[0], datasets.list_all(owner, "", "only", limit=None)[0], found)
        return _erase(conn, "dataset", found.id)
    return _delete(owner, rows)


@dataclass
class DocumentPlan:
    """Everything that goes with a document."""
    document: documents.Document
    older: list[documents.Document] = field(default_factory=list)       # earlier contents of a file with this name
    tables: list[datasets.Dataset] = field(default_factory=list)        # taken from these documents, and listed by no other
    uploads: list = field(default_factory=list)                         # the ids of the records of their uploaded files

    @property
    def documents(self) -> list[documents.Document]:
        return [self.document, *self.older]


def plan_document(owner, document_id: str) -> DocumentPlan | None:
    every, _ = documents.list_all(owner, limit=None)
    doc = next((d for d in every if str(d.id) == str(document_id).lower()), None)
    if doc is None:
        return None
    plan = DocumentPlan(doc, [d for d in every if d.id != doc.id and (d.name, d.file_type) == (doc.name, doc.file_type) and d.created_at < doc.created_at])
    going = {d.id for d in plan.documents}
    tables, _ = datasets.list_all(owner, "", "only", limit=None)
    listed = documents.match_tables(every, tables)
    kept = {t.id for d in every if d.id not in going for t in listed[d.id]}
    plan.tables = list({t.id: t for d in plan.documents for t in listed[d.id] if t.id not in kept}.values())
    files = {(d.file_sha256, d.file_type) for d in plan.documents}
    plan.uploads = [i for i, name, sha in datasets.document_files(owner) if (sha, documents.file_type(name)) in files]
    return plan


def document(owner, document_id: str) -> bool:
    """Raises Busy when the document is still being indexed after WAIT_S."""
    plan = plan_document(owner, document_id)
    if plan is None:
        return False
    for d in plan.documents:
        in_use.stop(d.id)
    end = time.monotonic() + WAIT_S
    if not all([in_use.wait_until_idle(d.id, max(end - time.monotonic(), 0)) for d in plan.documents]):
        for d in plan.documents:
            in_use.go_on(d.id)
        raise Busy()

    def rows(conn) -> bool:
        gone = [_erase(conn, "document", d.id) for d in plan.documents]
        for i in [*(t.id for t in plan.tables), *plan.uploads]:
            _erase(conn, "dataset", i)
        return gone[0]
    try:
        done = _delete(owner, rows)
        for d in plan.documents:
            index_jobs.forget(str(owner), str(d.id))
        return done
    except BaseException:
        for d in plan.documents:
            in_use.go_on(d.id)
        raise


def answer(owner, item_id: str) -> bool:
    found = saved.get_answer(owner, item_id)
    if found is None:
        return False

    def rows(conn) -> bool:
        if found.kind == "follow_up":
            saved.remove_from_report(conn, owner, found.body, found.title)
        return _erase(conn, "history", found.id)
    return _delete(owner, rows)


def result(owner, item_id: str) -> bool:
    found = saved.get_result(owner, item_id)
    return found is not None and _delete(owner, lambda conn: _erase(conn, "result", found.id))


def _erase(conn, what: str, item_id) -> bool:
    return conn.execute(f"SELECT ast_erase_{what}(%s)", (item_id,)).fetchone()[0]


_turns: dict[str, threading.RLock] = {}


def _turn(owner) -> threading.RLock:
    """One deletion of a user at a time, its files included."""
    return _turns.setdefault(str(owner), threading.RLock())


def _delete(owner, rows) -> bool:
    """Runs `rows` in one transaction, then removes the files it noted. The memory is cleared in any case: what is kept there is
    only a copy, and it is not known which part of it came from the item."""
    owner = str(owner)
    audit_log.flush()                   # what is still on its way is about the item too
    with _turn(owner):
        before = _results(owner)
        with database.transaction(owner) as conn:
            done = rows(conn)
        for gone in before - _results(owner):
            result_store.forget(owner, gone)
        _forget(owner)
        if done:
            try:
                finished = _clear_notes(owner)
            except database.DatabaseUnavailable:        # the item is deleted; its files are noted
                finished = False
            if not finished:
                finish_in_background()
    return done


def _results(owner: str) -> set[str]:
    """The names under which the whole tables of this user's saved joins are kept in memory."""
    with database.transaction(owner) as conn:
        return {r[0].hex for r in conn.execute("SELECT id FROM results WHERE user_id = %s", (owner,)).fetchall()}


def _forget(owner: str) -> None:
    """Everything the memory holds that was made from this user's data, except tables of joins, which have an id of their own."""
    for cache in (cache_layer, session_cache, profiler, llm_provider):
        cache.forget(owner)
    audit_ledger.store_drop((owner,))


# ── the noted files ──────────────────────────────────────────────────────────

def _clear_notes(owner: str = "") -> bool:
    """Removes what is noted, for one user or for all. False when something is left to try again."""
    with database.transaction() as conn:
        notes = [r[0] for r in conn.execute("SELECT path FROM erasures WHERE %s = '' OR path = 'users/' || %s OR starts_with(path, 'users/' || %s || '/') "
                                            "ORDER BY path", (owner, owner, owner)).fetchall()]
    left = 0
    for note in notes:
        match = _NOTE.fullmatch(note)
        if match is None:
            print("[erase] a note names no file of this app, so it was left alone", flush=True)
            continue
        with _turn(match[1]):
            try:
                done = _remove(match[1], match[2])
            except OSError as e:
                print(f"[erase] a file could not be removed yet: {type(e).__name__}", flush=True)
                done = False
            if done:
                _cross_off(note)
            else:
                left += 1
    return left == 0


def _remove(owner: str, what: str | None) -> bool:
    """Removes a user's folder (what: None), makes the document index new, or removes one file."""
    if what is None:
        return _remove_folder(owner)
    if what == "chroma":
        return _rebuild_index(owner)
    path = os.path.join(local_store.user_dir(owner), *what.split("/"))
    with local_store.lock(owner):
        if what.startswith("uploads/") and datasets.uses_upload(owner, os.path.basename(path)[:-len(".bin")]):
            return True                 # uploaded again since
        if os.path.exists(path):
            os.remove(path)
    return True


def _cross_off(note: str) -> None:
    with database.transaction() as conn:
        conn.execute("DELETE FROM erasures WHERE path = %s", (note,))


def _rebuild_index(owner: str) -> bool:
    folder = os.path.join(local_store.user_dir(owner), "chroma")
    if not any(os.path.isdir(folder + e) for e in ("", ".new", ".old")):
        return True
    from rag import rag_engine
    return rag_engine.rebuild_index(owner, lambda: {d.collection for d in documents.list_all(owner, limit=None)[0]}, WAIT_S)


def _remove_folder(owner: str) -> bool:
    with database.transaction() as conn:
        if accounts.exists(conn, owner):
            print("[erase] a folder is noted for removal although its account is there, so it was left alone", flush=True)
            return False
    engine = sys.modules.get("rag.rag_engine")
    if engine is None:                  # not loaded: no index is open
        _remove_tree(local_store.user_dir(owner))
        return True
    with engine.closed_index(owner, WAIT_S) as free:
        if free:
            _remove_tree(local_store.user_dir(owner))
        return free


def _remove_tree(path: str) -> None:
    import shutil
    for attempt in range(20):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.lexists(path):
            return
        time.sleep(0.1)
    raise OSError("the folder is still in use")


# ── a whole account ──────────────────────────────────────────────────────────

def everything(user_id, own_requests: int = 0) -> bool:
    """Deletes the account. True when all of it is gone, False when files are left that are tried again in the background.
    `own_requests`: how many of the running requests of this user are the one that asks for this."""
    owner = str(user_id)
    _mark(owner)
    return _finish_account(owner, own_requests)


def _mark(owner: str) -> None:
    with database.transaction() as conn:
        accounts.start_erasing(conn, owner)


def _finish_account(owner: str, own_requests: int = 0) -> bool:
    try:
        with _turn(owner):
            idle = _stop_work(owner, own_requests)
            _forget_account(owner)
            _erase_account(owner)
            gone = _clear_notes(owner)
            _forget_account(owner)      # what a last running request may have put back
    except Exception:
        finish_in_background()
        raise
    if not (gone and idle):
        _watched.add(owner)
        finish_in_background()
    return gone


def _stop_work(owner: str, own_requests: int) -> bool:
    in_use.stop(owner)
    return in_use.wait_until_idle(owner, WAIT_S, own_requests)


def _forget_account(owner: str) -> None:
    _forget(owner)
    result_store.forget(owner)
    index_jobs.forget(owner)
    rate_limiter.limiter.forget(owner)


def _erase_account(owner: str) -> None:
    audit_log.flush()                   # not needed for the details: the database drops those of a user who is gone
    with database.transaction(owner) as conn:
        conn.execute("SELECT ast_erase_user()")


# ── finishing ────────────────────────────────────────────────────────────────

_watched: set[str] = set()              # deleted accounts for which a request was still running: it could have left a file
_finisher: threading.Thread | None = None
_finisher_lock = threading.Lock()
_again = False                          # something was left behind while the thread was working


def resume() -> bool:
    """Finishes every deletion that has begun. True when nothing is left to do."""
    with database.transaction() as conn:
        unfinished = accounts.being_erased(conn)
    for owner in unfinished:
        with _turn(owner):
            _stop_work(owner, 0)
            _forget_account(owner)
            _erase_account(owner)
    done = _clear_notes()
    for owner in list(_watched):
        if not in_use.wait_until_idle(owner, 0):
            done = False
            continue
        _forget_account(owner)
        with _turn(owner):
            if _remove(owner, None):
                _watched.discard(owner)
            else:
                done = False
    return done


def finish_in_background() -> None:
    """Tries until everything is done. One such thread is enough."""
    global _finisher, _again
    with _finisher_lock:
        _again = True
        if _finisher is None or not _finisher.is_alive():
            _finisher = threading.Thread(target=_keep_trying, name="erase-finisher", daemon=True)
            _finisher.start()


def _keep_trying() -> None:
    global _finisher, _again
    attempt = 0
    while True:
        time.sleep(RETRY_S[min(attempt, len(RETRY_S) - 1)])
        attempt += 1
        with _finisher_lock:
            _again = False
        try:
            done = resume()
            with _finisher_lock:
                if done and not _again:
                    _finisher = None
                    return
        except Exception as e:
            print(f"[erase] a deletion is not finished yet: {type(e).__name__}", flush=True)
