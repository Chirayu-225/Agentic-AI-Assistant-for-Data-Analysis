"""
old_chroma.py - brings the document indexes over that were made before each document had files of its own (index_files.py).

They are in one Chroma folder for each user, data/users/<user id>/chroma/. bring_over(owner) does this, nothing is embedded again:
    1. read each document's passages and vectors and write them as new index files
    2. read the old folder a second time, and compare it with what is in the new files
    3. switch the record of each document that is the same to its new files
    4. remove the old folder, once every document that has an index in it was switched
A document that cannot be read or compared keeps the old folder. It is named in the log by its id, is tried again at the next
start, and can be indexed again on the page. A stop at any point is safe: until step 3 the old index is the only one there is, and
the next start does what is missing.

The folder is read in another process (old_chroma_reader.py), so a damaged one cannot end the app. One process of the app at a time
works on a user's folder. When no such folder is left, Chroma itself is not needed any more.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Iterator, Optional

import numpy as np

from rag import index_files
from storage import documents, in_use, local_store, work_locks
from storage.space import personal

RECORD_LIMIT_S = 300                    # for one document
GONE, KEPT, LATER = "gone", "kept", "later"
_READER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "old_chroma_reader.py")
_failed: set[uuid.UUID] = set()         # not tried again before the next start, except when a deletion needs the folder


def folder(owner) -> str:
    return os.path.join(local_store.user_dir(owner), "chroma")


def _all(owner) -> list[str]:
    """The folder, and what an interrupted deletion of an earlier version may have left beside it."""
    return [folder(owner) + ending for ending in ("", ".new", ".old")]


def there(owner) -> bool:
    return any(map(os.path.isdir, _all(owner)))


def lock(owner, seconds: float):
    return work_locks.exclusive("old index", owner, seconds)


def bring_over(owner, seconds: float = 20) -> str:
    """GONE: no old folder is left. KEPT: a document could not be brought over. LATER: it was not possible to try."""
    if not there(owner):
        return GONE
    try:
        with in_use.working(owner), lock(owner, seconds) as held:
            return LATER if held is None else _bring_over(owner, held)
    except in_use.BeingDeleted:
        return LATER


def for_document(owner, doc: documents.Document) -> documents.Document:
    """The document with its index, brought over now when the start has not come to it yet."""
    if doc.status != "ready" or index_files.exists(doc.index, owner) or doc.id in _failed or not there(owner):
        return doc
    bring_over(owner)
    return documents.get(owner, doc.id) or doc


def without_deleted(owner, seconds: float) -> bool:
    """After a deletion: the old folder still has the deleted text, so it must go. The other documents are brought over first. One
    that cannot be loses its old index, which nobody could read, and can be indexed again. False: to be tried again."""
    what = bring_over(owner, seconds)
    if what == KEPT:
        with lock(owner, seconds) as held:
            if held is None:
                return False
            print("[index] an old index folder was removed with an index that could not be copied, because it held a deleted document", flush=True)
            _remove(owner)
            return True
    return what == GONE


def _remove(owner) -> None:
    for path in _all(owner):
        index_files.remove_folder(path)


def _waiting(owner) -> list[documents.Document]:
    return [d for d in documents.list_all(owner, limit=None)[0] if d.status == "ready" and not index_files.exists(d.index, owner)]


def _bring_over(owner: str, held) -> str:
    path, new, old = _all(owner)
    if not os.path.isdir(path) and os.path.isdir(new):
        os.rename(new, path)            # an earlier version was stopped between two renames: the new one was complete
    without = set()                     # documents that have no index in the old folder: nothing to wait for
    todo = _waiting(owner) if os.path.isdir(path) else []
    if todo:
        if importlib.util.find_spec("chromadb") is None:
            print("[index] old document indexes are waiting to be copied, but chromadb is not installed", flush=True)
            return LATER
        written = {}
        for doc, found in _read(owner, path, todo):
            if found is None:
                without.add(doc.id)
                _failed.add(doc.id)
            elif isinstance(found, str):
                _could_not(doc, "read", found)
            else:
                name = _write(owner, doc, found)
                if name is not None:
                    written[doc.id] = name
        again = [d for d in todo if d.id in written]
        for doc, found in _read(owner, path, again) if again else ():
            _switch_if_same(owner, doc, written[doc.id], found)
    if [d for d in _waiting(owner) if d.id not in without]:
        return KEPT
    if not held.held():
        return LATER                    # the lock was lost: another process may be reading the folder
    _remove(owner)
    return GONE


def _could_not(doc: documents.Document, what: str, why: str) -> None:
    _failed.add(doc.id)
    print(f"[index] document {doc.id}: its old index could not be {what} ({why}), so the old folder stays", flush=True)


def _write(owner: str, doc: documents.Document, found: index_files.Index) -> Optional[str]:
    if doc.chunk_count is not None and doc.chunk_count != len(found.passages):
        _could_not(doc, "copied", "passages are missing")
        return None
    name = index_files.new_name(doc.id.hex)
    try:
        with in_use.working(owner, doc.id):
            index_files.write(name, found.passages, found.vectors, owner)
    except in_use.BeingDeleted:
        in_use.refuse_if_stopped(owner)
        return None                     # only this document
    except OSError as e:
        _could_not(doc, "copied", type(e).__name__)
        return None
    return name


def _same(a: index_files.Index, b: index_files.Index) -> bool:
    return a.passages == b.passages and a.vectors.shape == b.vectors.shape and np.array_equal(a.vectors, b.vectors)


def _switch_if_same(owner: str, doc: documents.Document, name: str, found) -> None:
    try:
        with in_use.working(owner, doc.id):
            try:
                same = isinstance(found, index_files.Index) and _same(index_files.read(name, owner), found)
            except (KeyError, OSError):
                same = False
            if not same:
                index_files.remove(name, owner)
                _could_not(doc, "compared", found if isinstance(found, str) else "it is not the same")
            # an error here leaves the new files: whether the record was switched is not certain, and the next start knows
            elif not documents.take_index(owner, doc.id, uuid.UUID(name.split("/")[1]), doc.index_id):
                index_files.remove(name, owner)         # deleted or indexed again meanwhile
            else:
                _failed.discard(doc.id)
    except in_use.BeingDeleted:
        index_files.remove(name, owner)
        in_use.refuse_if_stopped(owner)


# ── the other process ────────────────────────────────────────────────────────

def _read(owner: str, path: str, docs: list[documents.Document]) -> Iterator[tuple[documents.Document, object]]:
    """Each document with its Index, None when the folder has none for it, or the kind of error. When the other process ends in the
    middle of a document, that one is the error and the rest is read by a new one."""
    left = list(docs)
    while left:
        at = 0
        try:
            for found in _records(owner, path, [d.id.hex for d in left]):
                yield left[at], found
                at += 1
        except _CannotOpen:
            in_use.refuse_if_stopped(owner)
            yield from ((d, "the folder cannot be opened") for d in left)
            return
        if at == len(left):
            return
        in_use.refuse_if_stopped(owner)
        yield left[at], "the folder is damaged"
        left = left[at + 1:]


class _CannotOpen(Exception):
    pass


def _records(owner: str, path: str, names: list[str]) -> Iterator[object]:
    if not os.path.isfile(os.path.join(path, "chroma.sqlite3")):
        raise _CannotOpen()             # trying would make a new, empty one
    keep = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "NUMBER_OF_PROCESSORS")}
    child = subprocess.Popen([sys.executable, "-P", _READER, path], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             cwd=tempfile.gettempdir(), env=keep, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    last, ended = [time.monotonic()], threading.Event()

    def watch() -> None:
        while not ended.wait(0.2):
            if in_use.is_stopped(owner) or time.monotonic() - last[0] > RECORD_LIMIT_S:
                child.kill()
                return
    threading.Thread(target=watch, name="old-index-watch", daemon=True).start()
    try:
        try:
            child.stdin.write(json.dumps(names).encode())
            child.stdin.close()
        except OSError:
            raise _CannotOpen() from None
        about, _ = _record(child.stdout)
        if about is None:
            raise _CannotOpen()
        have = set(about["names"])
        for name in names:
            about, data = _record(child.stdout)
            last[0] = time.monotonic()
            if about is None or about["name"] != name:
                return
            if name not in have:
                yield None
            elif "error" in about:
                yield about["error"]
            else:
                yield index_files.Index(about["passages"], np.frombuffer(data, dtype=np.float32).reshape(-1, about["width"]))
    finally:
        ended.set()
        child.stdout.close()
        try:
            child.wait(5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(30)


def _record(stream) -> tuple[Optional[dict], bytes]:
    head = stream.read(8)
    if len(head) < 8:
        return None, b""
    size = int.from_bytes(head, "big")
    text = stream.read(size)
    if len(text) < size:
        return None, b""
    about = json.loads(text)
    data = stream.read(about["bytes"])
    return (about, data) if len(data) == about["bytes"] else (None, b"")


# ── at start ─────────────────────────────────────────────────────────────────

def bring_all_over(is_known) -> None:
    """For every user this database knows. Never raises: the app runs without it."""
    before = [personal(u) for u in local_store.places_on_disk() if not u.team and there(u)]          # teams came later than Chroma went
    for owner in before:
        try:
            if is_known(owner):
                bring_over(owner)
        except Exception as e:
            print(f"[index] old document indexes could not be copied yet: {type(e).__name__}", flush=True)
    if before:
        left = sum(map(there, before))
        print(f"[index] old index folders: {len(before) - left} copied and removed, {left} left"
              + ("" if left else ". Chroma is not needed any more"), flush=True)
