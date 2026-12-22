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

SEVERAL PROCESSES. One deletion of a user takes place at a time, in whichever process: _turn(). Whoever finishes one holds the
same lock, and the others skip it. Before a document or an account goes, every process is told to end its work on it, and is
waited for (storage/in_use.py). Afterwards every process is told to forget what it kept in memory.

A file that is still in use (Windows does not let go of it) is tried again in the background until it is gone.

What goes with an item, in words for the confirmation, is in goes_with.py; it uses the same plan_document() as the deletion.
"""
from __future__ import annotations

import contextlib
import os
import re
import threading
import time
from dataclasses import dataclass, field

from analysis import profiler
from audit import audit_ledger, audit_log
from auth import accounts
from llm import llm_provider
from rag import index_jobs, rag_engine
from security import rate_limiter
from storage import cache_layer, database, datasets, documents, in_use, local_store, result_store, saved, session_cache, work_locks

WAIT_S = 20.0            # how long a deletion waits for running work to end
RETRY_S = (1, 2, 5, 10, 30, 60)
_USER = r"users/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
_NOTE = re.compile(_USER + r"(?:/(chroma|(?:uploads|versions|results)/[0-9a-f-]{32,36}\.(?:bin|parquet)))?")


class Busy(RuntimeError):
    """str(e) is written for the user."""

    def __init__(self, why: str = "This document is being indexed right now. Try again in a moment."):
        super().__init__(why)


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
    ids = [d.id for d in plan.documents]
    left = lambda until=time.monotonic() + WAIT_S: max(until - time.monotonic(), 0)

    def rows(conn) -> bool:
        if not in_use.still_alone(*ids):
            raise database.DatabaseUnavailable("the locks of a deletion were lost, so nothing was deleted")
        gone = [_erase(conn, "document", d.id) for d in plan.documents]
        for i in [*(t.id for t in plan.tables), *plan.uploads]:
            _erase(conn, "dataset", i)
        return gone[0]
    deleted = False
    try:
        if not all([in_use.stop(i, left()) for i in ids]) or not all([in_use.wait_until_idle(i, left()) for i in ids]):
            raise Busy()
        deleted = _delete(owner, rows, ids)
        return deleted
    finally:
        for i in ids:
            (in_use.release if deleted else in_use.go_on)(i)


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


def _turn(owner, seconds: float = 0):
    """One deletion of a user at a time, its files included, in all processes. None when it was not free in time."""
    return work_locks.exclusive("turn", owner, seconds)


@contextlib.contextmanager
def _own_turn(owner):
    """The turn for the deletion of one item. When the whole account is being deleted meanwhile, that one waits for this request,
    so this one must not wait for it: the item goes with the account."""
    end = time.monotonic() + WAIT_S
    while True:
        in_use.refuse_if_stopped(owner)
        with _turn(owner) as turn:
            if turn is not None:
                yield
                return
        if time.monotonic() >= end:
            raise Busy("Something else of yours is being deleted right now. Try again in a moment.")
        time.sleep(0.05)


def _delete(owner, rows, document_ids=()) -> bool:
    """Runs `rows` in one transaction, then removes the files it noted. The memory is cleared in any case: what is kept there is
    only a copy, and it is not known which part of it came from the item."""
    owner = str(owner)
    audit_log.flush()                   # what is still on its way is about the item too
    with _own_turn(owner):
        before = _results(owner)
        with database.transaction(owner) as conn:
            done = rows(conn)
        if done:
            in_use.gone(document_ids)
        _forget_everywhere(owner, sorted(before - _results(owner)), [str(i) for i in document_ids] if done else [])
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


def _forget_everywhere(owner: str, results=(), document_ids=(), account: bool = False) -> None:
    """In this process now, and in the others as soon as they hear it."""
    signal = {"owner": owner, "results": list(results), "documents": list(document_ids), "account": account}
    _forget_signal(signal)
    size = 100                          # a signal may have 8,000 characters
    for start in range(0, max(len(signal["results"]), len(signal["documents"]), 1), size):
        work_locks.send(do="forget", **{k: v[start:start + size] if isinstance(v, list) else v for k, v in signal.items()})


def _forget_signal(signal: dict) -> None:
    """Now, and again when the work that is running for this user ends: it may put back what it has already read."""
    owner = signal["owner"]

    def forget() -> None:
        if signal["account"]:
            _forget_account(owner)
            return
        for gone in signal["results"]:
            result_store.forget(owner, gone)
        for gone in signal["documents"]:
            index_jobs.forget(owner, gone)
        _forget(owner)
    forget()
    in_use.after_work(owner, forget)


def _forget_all() -> None:
    """A signal may have been missed, so nothing that is kept in memory is certain to be still wanted."""
    cache_layer.clear_all()
    for cache in (session_cache, result_store, llm_provider.cached_llm_call):
        cache.clear()
    profiler._PROFILE_CACHE.clear()
    audit_ledger.store_drop(())
    index_jobs.forget_finished()


work_locks.on_signal("forget", _forget_signal)
work_locks.on_missed(_forget_all)


def _forget(owner: str) -> None:
    """Everything the memory holds that was made from this user's data, except tables of joins, which have an id of their own."""
    for cache in (cache_layer, session_cache, profiler, llm_provider):
        cache.forget(owner)
    audit_ledger.store_drop((owner,))


# ── the noted files ──────────────────────────────────────────────────────────

def _clear_notes(owner: str = "", idle: bool | None = None) -> bool:
    """Removes what is noted, for one user or for all. False when something is left to try again, or another process is at it.
    `idle`: whether the work for this deleted account has ended everywhere. None: not known yet."""
    with database.transaction() as conn:
        notes = [r[0] for r in conn.execute("SELECT path FROM erasures WHERE %s = '' OR path = 'users/' || %s OR starts_with(path, 'users/' || %s || '/') "
                                            "ORDER BY path", (owner, owner, owner)).fetchall()]
    left = 0
    for note in notes:
        match = _NOTE.fullmatch(note)
        if match is None:
            print("[erase] a note names no file of this app, so it was left alone", flush=True)
            continue
        with _turn(match[1]) as turn:
            if turn is None:
                left += 1
                continue
            if not _is_noted(note):
                continue                # another process has done it
            try:
                done = _remove(match[1], match[2], idle)
            except OSError as e:
                print(f"[erase] a file could not be removed yet: {type(e).__name__}", flush=True)
                done = False
            if done and turn.held():
                _cross_off(note)
            else:
                left += 1
    return left == 0


def _is_noted(note: str) -> bool:
    with database.transaction() as conn:
        return conn.execute("SELECT EXISTS (SELECT 1 FROM erasures WHERE path = %s)", (note,)).fetchone()[0]


def _remove(owner: str, what: str | None, idle: bool | None = None) -> bool:
    """Removes a user's folder (what: None), makes the document index new, or removes one file."""
    if what is None:
        return _remove_folder(owner, idle)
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
    return rag_engine.rebuild_index(owner, lambda: {d.collection for d in documents.list_all(owner, limit=None)[0]}, WAIT_S)


def _remove_folder(owner: str, idle: bool | None = None) -> bool:
    """True only when no process was working for the deleted account any more: one that was may still leave a file, so the note
    stays and the folder is removed again."""
    with database.transaction() as conn:
        if accounts.exists(conn, owner):
            print("[erase] a folder is noted for removal although its account is there, so it was left alone", flush=True)
            return False
    if idle is None:
        idle = _stop_work(owner, 0, 0)
    with rag_engine.closed_index(owner, WAIT_S) as free:
        if free:
            _remove_tree(local_store.user_dir(owner))
    if free and idle:
        in_use.release(owner)
    return free and idle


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
    gone = False
    try:
        with _turn(owner, WAIT_S) as turn:
            if turn is not None:        # else another process is finishing it
                idle = _stop_work(owner, own_requests)
                _forget_everywhere(owner, account=True)
                _erase_account(owner)
                gone = _clear_notes(owner, idle)
                _forget_everywhere(owner, account=True)     # what a last running request may have put back
    except Exception:
        finish_in_background()
        raise
    if not gone:
        finish_in_background()
    return gone


def _stop_work(owner: str, own_requests: int, seconds: float | None = None) -> bool:
    """In every process. False when some of it was still running after WAIT_S."""
    seconds = WAIT_S if seconds is None else seconds
    return in_use.stop(owner, seconds) and in_use.wait_until_idle(owner, seconds, own_requests)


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

_finisher: threading.Thread | None = None
_finisher_lock = threading.Lock()
_again = False                          # something was left behind while the thread was working


def resume() -> bool:
    """Finishes every deletion that has begun. True when nothing is left to do. One that another process is at is skipped and
    looked at again later, in case that process stops too."""
    def unfinished() -> list[str]:
        with database.transaction() as conn:
            return [str(u) for u in accounts.being_erased(conn)]
    skipped = False
    for owner in unfinished():
        with _turn(owner) as turn:
            if turn is None:
                skipped = True
            elif owner in unfinished():         # not finished by another process meanwhile
                idle = _stop_work(owner, 0)
                _forget_everywhere(owner, account=True)
                _erase_account(owner)
                _clear_notes(owner, idle)
                _forget_everywhere(owner, account=True)
    return _clear_notes() and not skipped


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
