"""
erase.py - deleting one item or a whole account, for good, and finishing a deletion that a stop interrupted.

    dataset, document, answer, result    delete one item of a workspace. False: it has no such item. NotYours: only another member may
    team(space, name)                    deletes the open team, for everybody in it. The name is typed as a confirmation
    everything(user_id)                  deletes the account with all that belongs to it
    resume()                             at start-up: finishes what a stop left behind

THE ORDER, for one item
    1. one transaction deletes the rows, erases the details of the audit entries and notes in `erasures` which files must go
    2. each noted file is removed, and its note is cleared
and for an account or a team
    1. it is marked as being erased: requests (and sign-ins) are refused from here on. An account that is the last owner of a team
       with others in it says first who takes over, or that the team goes too
    2. running work is stopped, the memory is cleared
    3. one transaction deletes it with every row and notes its folder
    4. the folder is removed, and the note is cleared
A stop before the transaction leaves the mark, a later one leaves the note. resume() looks for both.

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
from rag import index_files, old_chroma
from security import rate_limiter
from storage import cache_layer, database, datasets, documents, in_use, local_store, result_store, saved, session_cache, work_locks
from storage.space import Person, Place, Space, personal

WAIT_S = 20.0            # how long a deletion waits for running work to end
RETRY_S = (1, 2, 5, 10, 30, 60)
_PLACE = r"(users|workspaces)/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
_NOTE = re.compile(_PLACE + r"(?:/(chroma|index/[0-9a-f]{32}|(?:uploads|versions|results)/[0-9a-f-]{32,36}\.(?:bin|parquet)))?")


class Busy(RuntimeError):
    """str(e) is written for the user."""

    def __init__(self, why: str = "This document is being indexed right now. Try again in a moment."):
        super().__init__(why)


class NotYours(RuntimeError):
    """str(e) is written for the user."""

    def __init__(self, used_by_others: bool = False):
        super().__init__("Other people in the team have saved answers, results, cleaned versions, notes, a regular table or a weekly brief of this, which would go too. Only an owner can delete it. Nothing was deleted."
                         if used_by_others else "Only the person who added this, or an owner of the workspace, can delete it. Nothing was deleted.")


# ── one item ─────────────────────────────────────────────────────────────────

_TABLE = {"dataset": "datasets", "document": "documents", "history": "history", "result": "results"}


def refuse_if_not_allowed(owner: Space, what: str, *ids) -> None:
    """In words, before anything is done. The functions that delete ask the same again."""
    with database.transaction(owner) as conn:
        for i in ids:
            if not conn.execute("SELECT ast_may_erase(%s, %s)", (what, i)).fetchone()[0]:
                raise NotYours(conn.execute(f"SELECT ast_others_use(%s, %s) AND EXISTS (SELECT 1 FROM {_TABLE[what]} WHERE id = %s AND created_by = ast_current_user())",
                                            (what, i, i)).fetchone()[0])


def dataset(owner, dataset_id: str) -> bool:
    found = datasets.get(owner, dataset_id)
    if found is None:
        return False
    refuse_if_not_allowed(owner, "dataset", found.id)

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
    refuse_if_not_allowed(owner, "document", *(d.id for d in plan.documents))
    refuse_if_not_allowed(owner, "dataset", *(t.id for t in plan.tables), *plan.uploads)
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
    refuse_if_not_allowed(owner, "history", found.id)

    def rows(conn) -> bool:
        if found.kind == "follow_up":
            saved.remove_from_report(conn, owner, found.body, found.title)
        return _erase(conn, "history", found.id)
    return _delete(owner, rows)


def result(owner, item_id: str) -> bool:
    found = saved.get_result(owner, item_id)
    if found is None:
        return False
    refuse_if_not_allowed(owner, "result", found.id)
    return _delete(owner, lambda conn: _erase(conn, "result", found.id))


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


def _delete(owner: Space, rows, document_ids=()) -> bool:
    """Runs `rows` in one transaction, then removes the files it noted. The memory is cleared in any case: what is kept there is
    only a copy, and it is not known which part of it came from the item."""
    audit_log.flush()                   # what is still on its way is about the item too
    with _own_turn(owner):
        before = _results(owner)
        with database.transaction(owner) as conn:
            done = rows(conn)
        if done:
            in_use.gone(document_ids)
        _forget_everywhere(str(owner), sorted(before - _results(owner)))
        if done:
            try:
                finished = _clear_notes(owner)
            except database.DatabaseUnavailable:        # the item is deleted; its files are noted
                finished = False
            if not finished:
                finish_in_background()
    return done


def _results(owner: Space) -> set[str]:
    """The names under which the whole tables of this user's saved joins are kept in memory."""
    with database.transaction(owner) as conn:
        return {r[0].hex for r in conn.execute("SELECT id FROM results WHERE workspace_id = %s", (str(owner),)).fetchall()}


def _forget_everywhere(owner: str, results=(), account: bool = False) -> None:
    """In this process now, and in the others as soon as they hear it."""
    signal = {"owner": owner, "results": list(results), "account": account}
    _forget_signal(signal)
    size = 100                          # a signal may have 8,000 characters
    for start in range(0, max(len(signal["results"]), 1), size):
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


work_locks.on_signal("forget", _forget_signal)
work_locks.on_missed(_forget_all)


def _forget(owner: str) -> None:
    """Everything the memory holds that was made from this user's data, except tables of joins, which have an id of their own."""
    for cache in (cache_layer, session_cache, profiler, llm_provider):
        cache.forget(owner)
    audit_ledger.store_drop((owner,))


# ── the noted files ──────────────────────────────────────────────────────────

def _clear_notes(place: Place | None = None, idle: bool | None = None) -> bool:
    """Removes what is noted, for one workspace or for all. False when something is left to try again, or another process is at it.
    `idle`: whether the work for this deleted account has ended everywhere. None: not known yet."""
    with database.transaction() as conn:
        folder = place.folder if place is not None else ""
        notes = [r[0] for r in conn.execute("SELECT path FROM erasures WHERE %s = '' OR path = %s OR starts_with(path, %s || '/') ORDER BY path",
                                            (folder, folder, folder)).fetchall()]
    left = 0
    for note in notes:
        match = _NOTE.fullmatch(note)
        if match is None:
            print("[erase] a note names no file of this app, so it was left alone", flush=True)
            continue
        its = Place(match[2], team=match[1] == "workspaces")
        with _turn(its) as turn:
            if turn is None:
                left += 1
                continue
            if not _is_noted(note):
                continue                # another process has done it
            try:
                done = _remove(its, match[3], idle)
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


def _remove(owner: Place, what: str | None, idle: bool | None = None) -> bool:
    """Removes the folder of a workspace (what: None), the index of a document, what an old index folder holds of it, or one file."""
    if what is None:
        return _remove_folder(owner, idle)
    if what == "chroma":
        return old_chroma.without_deleted(personal(owner), WAIT_S)
    if what.startswith("index/"):
        index_files.remove_document(what[len("index/"):], owner)
        return True
    path = os.path.join(local_store.user_dir(owner), *what.split("/"))
    with local_store.lock(owner):
        if what.startswith("uploads/") and what in datasets.recorded(owner):
            return True                 # uploaded again since
        if os.path.exists(path):
            os.remove(path)
    return True


def _cross_off(note: str) -> None:
    with database.transaction() as conn:
        conn.execute("DELETE FROM erasures WHERE path = %s", (note,))


def _remove_folder(owner: Place, idle: bool | None = None) -> bool:
    """True only when no process was working for the deleted account any more: one that was may still leave a file, so the note
    stays and the folder is removed again."""
    if accounts.is_known(owner):
        print("[erase] a folder is noted for removal although its account or workspace is there, so it was left alone", flush=True)
        return False
    if idle is None:
        idle = _stop_work(str(owner), 0, 0)
    with old_chroma.lock(owner, WAIT_S) as alone:         # nobody is reading an old index folder
        free = alone is not None
        if free:
            _remove_tree(local_store.user_dir(owner))
    if free and idle:
        in_use.release(str(owner))
    return free and idle


def _remove_tree(path: str) -> None:
    import shutil
    for attempt in range(20):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.lexists(path):
            return
        time.sleep(0.1)
    raise OSError("the folder is still in use")


# ── a whole account, a whole team ────────────────────────────────────────────

class ChooseFirst(RuntimeError):
    """str(e) is written for the user."""

    def __init__(self):
        super().__init__("Say for each team below who takes it over, or that it is deleted. Nothing was deleted yet.")


class NotTheTeam(RuntimeError):
    """str(e) is written for the user."""


def everything(user_id, own_requests: int = 0, teams: dict[str, str] | None = None) -> bool:
    """Deletes the account. True when all of it is gone, False when files are left that are tried again in the background.
    `own_requests`: how many of the running requests of this user are the one that asks for this. `teams`: accounts.start_erasing()."""
    if not accounts.start_erasing(Person(user_id), teams or {}):
        raise ChooseFirst()
    teams_too = lambda: [p for p in _marked() if p.team]
    done = all([_finish(p) for p in teams_too()])           # first those that go with the account
    done = _finish(Place(user_id, team=False), own_requests) and done
    if teams_too():             # everybody else has left it in this moment
        finish_in_background()
    return done


def _marked() -> list[Place]:
    with database.transaction() as conn:
        return accounts.being_erased(conn)


def team(space: Space, name: str, own_requests: int = 0) -> bool:
    """Deletes the open team for everybody. Raises NotTheTeam when this person may not, or typed another name."""
    with database.transaction(space) as conn:
        how = conn.execute("SELECT ast_begin_erase_team(%s)", (name,)).fetchone()[0]
    if how != "done":
        raise NotTheTeam("Type the name of the team exactly as it is written above. Nothing was deleted." if how == "wrong name" else
                         "Only an owner of this team can delete it. Nothing was deleted.")
    return _finish(Place(space, team=True), own_requests)


def _finish(place: Place, own_requests: int = 0) -> bool:
    gone = False
    try:
        with _turn(place, WAIT_S) as turn:
            if turn is not None:        # else another process is finishing it
                gone = _all_of(place, _stop_work(str(place), own_requests))
    except Exception:
        finish_in_background()
        raise
    if not gone:
        finish_in_background()
    return gone


def _all_of(place: Place, idle: bool) -> bool:
    """The rows, the files and the memory of one that is marked, in this turn."""
    _forget_everywhere(str(place), account=True)
    _erase_rows(place)
    gone = _clear_notes(place, idle)
    _forget_everywhere(str(place), account=True)        # what a last running request may have put back
    return gone


def _stop_work(owner: str, own_requests: int, seconds: float | None = None) -> bool:
    """In every process. False when some of it was still running after WAIT_S."""
    seconds = WAIT_S if seconds is None else seconds
    return in_use.stop(owner, seconds) and in_use.wait_until_idle(owner, seconds, own_requests)


def _forget_account(owner: str) -> None:
    _forget(owner)
    result_store.forget(owner)
    rate_limiter.limiter.forget(owner)


def _erase_rows(place: Place) -> None:
    audit_log.flush()                   # not needed for the details: the database drops those of an account or a team that is gone
    if place.team:
        with database.transaction() as conn:
            conn.execute("SELECT ast_erase_team(%s)", (str(place),))
        return
    with database.transaction(Person(str(place))) as conn:
        conn.execute("SELECT ast_erase_user()")


# ── finishing ────────────────────────────────────────────────────────────────

_finisher: threading.Thread | None = None
_finisher_lock = threading.Lock()
_again = False                          # something was left behind while the thread was working


def resume() -> bool:
    """Finishes every deletion that has begun. True when nothing is left to do. One that another process is at is skipped and
    looked at again later, in case that process stops too."""
    skipped, seen = False, set()
    while waiting := [p for p in _marked() if p not in seen]:        # deleting an account can mark a team that has nobody else
        place = waiting[0]
        seen.add(place)
        with _turn(place) as turn:
            if turn is None:
                skipped = True
            elif place in _marked():         # not finished by another process meanwhile
                _all_of(place, _stop_work(str(place), 0))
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
